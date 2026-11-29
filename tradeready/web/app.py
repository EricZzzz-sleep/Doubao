"""TradeReady web app: public site, admin workspace, buyer portal, public passports and a JSON API.

Run locally:  uvicorn tradeready.web.app:app --reload        (TR_DATA=<folder> to pick the default company)
"""
import io
import json
import mimetypes
import os
import re
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path

import qrcode
import qrcode.image.svg
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from .. import analysis, auth, config, dashboard, db, export, llm
from ..ingest import file_path
from ..profile import Profile

HERE = Path(__file__).parent
GITHUB = "https://github.com/EricZzzz-sleep/doubao"
SEV_ORDER = "CASE severity WHEN 'blocker' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END"

app = FastAPI(title="TradeReady API", version="1.0", description="Trade-ready product data with the company in control.")
app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")
tpl = Jinja2Templates(directory=str(HERE / "templates"))
# version tag on the stylesheet so browsers fetch the new one after every change
tpl.env.globals["css_v"] = __import__("hashlib").md5((HERE / "static" / "app.css").read_bytes()).hexdigest()[:8]


# ------------------------------------------------------------------ access control
# public: site, sign-in, buyer view of passports · buyer: their portal · admin: everything

def _default_company():
    cs = auth.companies()
    want = config.DATA_DIR.name.lower()
    return next((s for s, c in cs.items() if Path(c["data"]).name.lower() == want), next(iter(cs), None))


def _is_public(request: Request) -> bool:
    p = request.url.path
    return (p in ("/", "/login", "/logout", "/health", "/favicon.ico") or p.startswith("/static/")
            or p.startswith("/dpp/") or p.startswith("/api/dpp/"))


@app.middleware("http")
async def gate(request: Request, call_next):
    user = request.session.get("user")
    slug = (user or {}).get("company") or request.session.get("company") or request.query_params.get("company") \
        or _default_company()
    c = auth.companies().get(slug)
    if c and Path(c["data"]).name.lower() != config.DATA_DIR.name.lower():
        config.set_data_dir(c["data"])
    request.state.company = slug
    if _is_public(request):
        return await call_next(request)
    if not user:
        return RedirectResponse(f"/login?next={request.url.path}", status_code=303)
    if user["role"] == "client" and not request.url.path.startswith("/client"):
        return RedirectResponse("/client", status_code=303)
    return await call_next(request)


app.add_middleware(SessionMiddleware, secret_key=auth.secret_key(), same_site="lax", max_age=60 * 60 * 12)


def _flags(con, product=None, status=None):
    q, a = "SELECT * FROM flags WHERE 1=1", []
    if product:
        q += " AND product=?"; a.append(product)
    if status:
        q += " AND status=?"; a.append(status)
    out = []
    for r in con.execute(q + f" ORDER BY {SEV_ORDER}, key", a):
        d = dict(r)
        ids = json.loads(d["evidence"] or "[]")
        d["evidence"] = [dict(x) for x in con.execute(
            f"SELECT * FROM facts WHERE id IN ({','.join('?' * len(ids))})", ids)] if ids else []
        out.append(d)
    return out


def render(request, name, active=None, crumb=None, **ctx):
    user = request.session.get("user")
    with db.connect() as con:
        prof = Profile(con)
        base = dict(
            user=user, active=active, crumb=crumb, github=GITHUB, ai=llm.available(),
            company=prof.self_name or config.DATA_DIR.name, companies=auth.companies(), current=request.state.company,
            short=prof.short, agreement=analysis.agreement()[0], as_of=config.AS_OF,
            demo_accounts=auth.demo_accounts_for_display(),
            open_blockers=con.execute("SELECT COUNT(*) FROM flags WHERE severity='blocker' AND status='open'").fetchone()[0])
    base.update(ctx)
    return tpl.TemplateResponse(request, name, base)


# ------------------------------------------------------------------ public site

@app.get("/", response_class=HTMLResponse)
def landing(request: Request):
    hero = {"item": "PART", "supplier": "Supplier"}
    with db.connect() as con:
        f = next((x for x in _flags(con) if x["rule"] in ("origin_conflict", "origin_unknown")), None)
        if f:
            sup = (db.facts(con, f["subject"], "supplier") or [{"value": None}])[0]["value"]
            hero = {"item": f["subject"], "supplier": Profile(con).short(sup) if sup else "Supplier"}
    return tpl.TemplateResponse(request, "landing.html", {
        "user": request.session.get("user"), "github": GITHUB, "hero": hero, "passports": _public_passports()})


def _public_passports():
    out = []
    for slug in auth.companies():
        p = config.OUT_DIR / f"{slug}.sqlite"
        if p.exists():
            with db.connect(p) as con:
                out += [{"slug": slug, "pn": r["pn"]} for r in con.execute("SELECT pn, customer_country FROM products")
                        if r["customer_country"] in analysis.EU]
    return out


@app.get("/health")
def health():
    return {"ok": True, "companies": list(auth.companies()), "ai": llm.available()}


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "", error: str = ""):
    return tpl.TemplateResponse(request, "login.html", {"next": next, "error": error, "user": None, "github": GITHUB,
                                                        "roles": auth.demo_accounts_for_display()})


@app.post("/login")
def login(request: Request, email: str = Form(...), password: str = Form(...), next: str = Form("")):
    u = auth.authenticate(email, password)
    if not u:
        return RedirectResponse("/login?error=1", status_code=303)
    request.session.clear()
    request.session["user"] = u
    if u["role"] == "client":
        return RedirectResponse("/client", status_code=303)
    return RedirectResponse(next if next.startswith("/") and next not in ("/", "/login", "/client") else "/overview",
                            status_code=303)


@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/", status_code=303)


@app.get("/switch")
def switch(request: Request, company: str):
    if company in auth.companies():
        request.session["company"] = company
    return RedirectResponse("/overview", status_code=303)


# ------------------------------------------------------------------ admin workspace

@app.get("/overview", response_class=HTMLResponse)
def overview(request: Request):
    with db.connect() as con:
        s = dashboard.admin_stats(con)
        nxt = [f for f in _flags(con, status="open") if f["severity"] == "blocker"][:4]
    return render(request, "overview.html", "overview", "Home", s=s, next=nxt)


@app.get("/review", response_class=HTMLResponse)
def review(request: Request):
    with db.connect() as con:
        allf = _flags(con)
    must = [x for x in allf if x["status"] == "open" and x["severity"] == "blocker"]
    check = [x for x in allf if x["status"] == "open" and x["severity"] == "warning"]
    done = [x for x in allf if x["status"] != "open"]
    return render(request, "review.html", "review", "To fix", must=must, check=check, done=done)


@app.get("/flag", response_class=HTMLResponse)
def flag(request: Request, key: str):
    with db.connect() as con:
        f = next((x for x in _flags(con) if x["key"] == key), None)
    if not f:
        raise HTTPException(404)
    return render(request, "flag.html", "review", "Finding", f=f)


@app.post("/flags/review")
def review_flag(request: Request, key: str = Form(...), decision: str = Form(...), note: str = Form(""),
                back: str = Form("/review")):
    who = request.session["user"]["email"]
    now = datetime.now().isoformat(timespec="seconds")
    with db.connect() as con:
        con.execute("UPDATE flags SET status=?, reviewer=?, note=?, reviewed_at=? WHERE key=?", (decision, who, note, now, key))
    db.save_review("flags", key, decision, who, note, now)
    return RedirectResponse(back, status_code=303)


@app.get("/api/explain")
def api_explain(key: str):
    with db.connect() as con:      # prepared answers are served even when no AI key is configured
        try:
            return llm.explain_flag(con, key)
        except Exception as e:  # no key and nothing prepared, or a model/network error
            return {"error": "AI is off on this server." if not llm.available() else f"AI request failed: {str(e)[:120]}"}


@app.get("/product/{pn}", response_class=HTMLResponse)
def product(request: Request, pn: str):
    with db.connect() as con:
        if not analysis.product(con, pn):
            raise HTTPException(404)
        a = analysis.cusma_analysis(con, pn)
        fl = _flags(con, pn) + [f for f in _flags(con, status="open")
                                if f["product"] is None and not f["key"].startswith("dpp:")]
    return render(request, "product.html", "overview", pn, a=a, flags=fl, pn=pn)


def _certificate(con, subject=None):
    certs = analysis.outgoing_certs(con)
    c = certs.get(subject) if subject else (next(iter(certs.values())) if certs else None)
    pns = c["covers"] if c else analysis.trade_products(con)
    a = {pn: analysis.cusma_analysis(con, pn) for pn in pns}
    blockers, seen = [], set()
    for f in [x for pn in pns for x in _flags(con, pn, "open")] + _flags(con, None, "open"):
        if f["severity"] == "blocker" and f["key"] not in seen and not f["key"].startswith("dpp:") \
                and (f["product"] in pns or f["product"] is None):
            seen.add(f["key"]); blockers.append(f)
    prof = Profile(con)
    importer = (c or {}).get("importer") or (a[pns[0]]["product"].get("customer") if pns else None)
    elements = [
        ("1. Certifier", (c or {}).get("certifier") or "Not chosen: should be someone who reviewed this evidence", None),
        ("2. Exporter", prof.self_name, None),
        ("3. Producer", "Same as exporter", None),
        ("4. Importer", importer, None),
        ("5. Description of goods", "; ".join(f"{pn} {a[pn]['product'].get('name') or ''} "
                                              f"({a[pn]['product'].get('customer_pn') or '-'})" for pn in pns), None),
        ("6. HS classification", "; ".join(f"{pn}: {a[pn]['hs'][0]['code']} (suggested)" for pn in pns if a[pn]["hs"]),
         "A customs broker confirms the 6-digit code"),
        ("7. Origin criterion", "; ".join(f"{pn}: pending · RVC {a[pn]['rvc_tv'][0]}–{a[pn]['rvc_tv'][1]} %" for pn in pns), None),
        ("8. Blanket period", f"{(c or {}).get('valid_from') or '?'} to {(c or {}).get('valid_to') or '?'}",
         "Supplier certifications must cover the whole period"),
        ("9. Signature and date", "Pending human sign-off", None),
    ]
    return {"elements": elements, "blockers": blockers, "products": a, "ready": not blockers, "cert": c}


@app.get("/certificate", response_class=HTMLResponse)
def certificate(request: Request, subject: str | None = None):
    with db.connect() as con:
        c = _certificate(con, subject)
        certs = list(analysis.outgoing_certs(con))
    return render(request, "certificate.html", "overview", "Certificate", c=c, certs=certs)


DPP_TEXT = {
    "en": {"title": "Digital Product Passport", "status": "Status", "pending": "Pending verification", "src": "Sources",
           "lots": "Material lots", "draft": "Internal draft said", "internal": "Internal review",
           "public": "Buyer view", "field": "Field", "value": "Value",
           "foot": "Every value is linked to the document it came from. Fields still being verified are not shown to buyers."},
    "fr": {"title": "Passeport numérique de produit", "status": "Statut", "pending": "Vérification en cours",
           "src": "Sources", "lots": "Lots de matière", "draft": "Le brouillon interne indiquait",
           "internal": "Révision interne", "public": "Vue acheteur", "field": "Champ", "value": "Valeur",
           "foot": "Chaque valeur est liée au document source. Les champs en cours de vérification ne sont pas montrés aux acheteurs."},
}


def _qr_svg(url):
    img = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=1)
    buf = io.BytesIO(); img.save(buf)
    return buf.getvalue().decode().replace("<svg ", '<svg width="100%" height="100%" ', 1)


@app.get("/dpp/{pn}", response_class=HTMLResponse)
def passport(request: Request, pn: str, lang: str = "en", view: str = "public"):
    user = request.session.get("user")
    if view == "internal" and not (user and user["role"] == "admin"):
        view = "public"
    lang = lang if lang in DPP_TEXT else "en"
    with db.connect() as con:
        if not analysis.product(con, pn):
            raise HTTPException(404)
        d = analysis.dpp(con, pn)
        dpp_flags = {f["subject"][4:]: f for f in _flags(con, pn) if f["subject"].startswith("DPP:")}
    url = f"{str(request.base_url).rstrip('/')}/dpp/{pn}?company={request.state.company}&lang={lang}"
    layout = "app.html" if user and user["role"] == "admin" else "site.html"
    return render(request, "dpp.html", "overview", f"{pn} passport", d=d, lang=lang, view=view, qr=_qr_svg(url),
                  dpp_flags=dpp_flags, T=DPP_TEXT[lang], pn=pn, layout=layout,
                  q=f"&company={request.state.company}" if layout == "site.html" else "")


@app.get("/doc", response_class=HTMLResponse)
def doc(request: Request, id: str, page: int = 1, q: str = ""):
    with db.connect() as con:
        d = con.execute("SELECT * FROM documents WHERE id=?", (id,)).fetchone()
        if not d:
            raise HTTPException(404)
        if d["status"] == "sensitive":
            pages = [(1, "[Withheld: marked sensitive. Not processed, not sent to any AI model, not shown.]")]
        else:
            pages = [(r["page"], r["text"]) for r in con.execute(
                "SELECT page, text FROM pages WHERE doc_id=? ORDER BY page", (id,))]
        fs = [dict(r) for r in con.execute("SELECT * FROM facts WHERE doc_id=? ORDER BY page, id", (id,))]
    has_file = file_path(id).exists() and d["status"] != "sensitive"
    return render(request, "doc.html", None, id.rsplit("/", 1)[-1], d=dict(d), pages=pages, facts=fs, q=q,
                  page=page, has_file=has_file, is_image=id.lower().endswith((".jpg", ".jpeg", ".png")),
                  is_pdf=id.lower().endswith(".pdf"))


@app.get("/raw")
def raw(id: str):
    with db.connect() as con:
        d = con.execute("SELECT status FROM documents WHERE id=?", (id,)).fetchone()
    if not d or d["status"] == "sensitive":
        raise HTTPException(404)
    p = file_path(id)
    if not p.exists():
        return HTMLResponse("<p style='font:14px system-ui;padding:20px'>The original file is not stored on this "
                            "hosted demo; its extracted text and facts are on the document page.</p>")
    return FileResponse(p, media_type=mimetypes.guess_type(p.name)[0] or "application/octet-stream")


@app.get("/ask", response_class=HTMLResponse)
def ask_page(request: Request, q: str = ""):
    out = None
    with db.connect() as con:
        trade, dpps = analysis.trade_products(con), analysis.passport_products(con)
        if q:
            try:
                out = dict(llm.ask(con, q))
                out["answer"] = re.sub(r"\s*\[#\d+\](?:\s*\[#\d+\])*", "", out.get("answer") or "")
            except Exception:
                out = {"answer": "Ask could not generate an answer. Please try again later.", "facts": []}
    sugg = [f"Where do the inputs of {trade[-1]} come from, and which are unproven?"] if trade else []
    sugg += [f"Where was the metal in {p} melted or cast, lot by lot?" for p in dpps[:1]]
    sugg.append("Which supplier certificates have expired or are about to expire?")
    return render(request, "ask.html", "ask", "Ask a question", q=q, out=out, suggestions=sugg,
                  ai=llm.available(llm.ASK_API_KEY))


# ------------------------------------------------------------------ add files: saved in the company's own folder, then re-read

JOBS = {}          # slug -> {"proc", "log", "started", "files"}
STEPS = [("ingest", "Reading your files"), ("classify", "Sorting them"), ("extract", "Finding the facts"),
         ("ai crawler", "AI is reading them"), ("rules", "Checking for problems"), ("done in", "Done")]


def _upload_dir():
    """Locally the company folder itself; on the read-only hosted demo a scratch folder."""
    d = config.DATA_DIR
    if d.exists() and os.access(d, os.W_OK):
        return d / "Uploads" / datetime.now().strftime("%Y-%m-%d"), True
    return Path("/tmp/tradeready-uploads") / request_slug_dir(), False


def request_slug_dir():
    return config.DB_PATH.stem


def _safe(name):
    parts = [p for p in Path(name.replace("\\", "/")).parts if p not in ("", ".", "..", "/") and not p.startswith(".")]
    return Path(*parts) if parts else None


def _save(files, dest):
    saved = []
    dest.mkdir(parents=True, exist_ok=True)
    for up in files:
        data = up.file.read()
        if not up.filename or not data:
            continue
        if up.filename.lower().endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                for info in z.infolist():
                    rel = _safe(info.filename)
                    if info.is_dir() or not rel or "__MACOSX" in rel.parts or info.file_size > 50_000_000:
                        continue
                    (dest / rel).parent.mkdir(parents=True, exist_ok=True)
                    (dest / rel).write_bytes(z.read(info))
                    saved.append(str(rel))
        else:
            rel = _safe(up.filename)
            if rel:
                (dest / rel.name).write_bytes(data)
                saved.append(rel.name)
    return saved


def _job_status(slug):
    j = JOBS.get(slug)
    if not j:
        return {"state": "idle"}
    log = Path(j["log"]).read_text(errors="ignore") if Path(j["log"]).exists() else ""
    step = next((label for key, label in reversed(STEPS) if key in log), "Starting")
    code = j["proc"].poll() if j.get("proc") else j.get("code")
    state = "running" if code is None else ("done" if code == 0 else "failed")
    return {"state": state, "step": "Done" if state == "done" else step, "files": j["files"],
            "seconds": int((j.get("ended") or datetime.now().timestamp()) - j["started"]),
            "error": log.strip().splitlines()[-1][:200] if state == "failed" and log.strip() else None}


@app.get("/upload", response_class=HTMLResponse)
def upload_page(request: Request):
    with db.connect() as con:
        n = con.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        recent = [dict(r) for r in con.execute(
            "SELECT d.id, d.doc_type, d.status, (SELECT COUNT(*) FROM facts f WHERE f.doc_id=d.id) n "
            "FROM documents d WHERE d.id LIKE 'Uploads/%' ORDER BY d.id DESC LIMIT 12")]
    return render(request, "upload.html", "upload", "Add files", n=n, recent=recent,
                  job=_job_status(request.state.company), hosted=not _upload_dir()[1])


@app.post("/upload")
def upload(request: Request, files: list[UploadFile] = File(...)):
    slug = request.state.company
    if _job_status(slug)["state"] == "running":
        return RedirectResponse("/upload", status_code=303)
    dest, local = _upload_dir()
    saved = _save(files, dest)
    if not saved:
        return RedirectResponse("/upload", status_code=303)
    log = config.OUT_DIR / f"{slug}.upload.log"
    env = dict(os.environ, TR_OUT=str(config.OUT_DIR))
    if local:   # full re-read of the company folder, AI included (cached for files it has seen before)
        cmd = [sys.executable, "-m", "tradeready.pipeline", "--data", str(config.DATA_DIR)] + (["--ai"] if llm.available() else [])
    else:       # hosted demo: add only the new files to the existing database, no AI (time limit)
        env["TR_DB"] = str(config.DB_PATH)
        cmd = [sys.executable, "-m", "tradeready.pipeline", "--data", str(dest), "--keep"]
    with open(log, "w") as fh:
        proc = subprocess.Popen(cmd, stdout=fh, stderr=subprocess.STDOUT, env=env, cwd=str(HERE.parent.parent))
    JOBS[slug] = {"proc": proc, "log": str(log), "started": datetime.now().timestamp(), "files": len(saved)}
    if not local:   # serverless functions stop after the response, so finish inside the request
        try:
            proc.wait(timeout=55)
        except subprocess.TimeoutExpired:
            proc.kill()
        JOBS[slug]["ended"] = datetime.now().timestamp()
    return RedirectResponse("/upload", status_code=303)


@app.get("/api/upload-status")
def upload_status(request: Request):
    j = JOBS.get(request.state.company)
    st = _job_status(request.state.company)
    if j and st["state"] != "running" and not j.get("ended"):
        j["ended"] = datetime.now().timestamp()
    return st


# ------------------------------------------------------------------ export: the documents you hand over

@app.get("/export", response_class=HTMLResponse)
def export_page(request: Request, lang: str = "en"):
    with db.connect() as con:
        rows = export.export_rows(con)
    return render(request, "export.html", "export", "Export documents", rows=rows, lang=lang if lang in export.T else "en")


@app.get("/export/{pn}/{kind}")
def export_file(request: Request, pn: str, kind: str, lang: str = "en"):
    lang = lang if lang in export.T else "en"
    url = f"{str(request.base_url).rstrip('/')}/dpp/{pn}?company={request.state.company}&lang={lang}"
    with db.connect() as con:
        if not analysis.product(con, pn):
            raise HTTPException(404)
        if kind == "certificate":
            data, name, mt = export.certificate_pdf(con, pn, lang), f"{pn}_CUSMA_certificate_{lang}.pdf", "application/pdf"
        elif kind == "passport":
            data, name, mt = export.passport_pdf(con, pn, lang, url=url), f"{pn}_product_passport_{lang}.pdf", "application/pdf"
        elif kind == "passport.json":
            data, name, mt = json.dumps(export.passport_json(con, pn), indent=2, ensure_ascii=False).encode(), \
                f"{pn}_passport.json", "application/json"
        elif kind == "pack":
            extra = {} if pn in analysis.trade_products(con) else {"url": url}
            data, name, mt = export.evidence_pack(con, pn, lang, **extra), f"{pn}_proof_pack_{lang}.zip", "application/zip"
        else:
            raise HTTPException(404)
    disp = "inline" if mt == "application/pdf" and request.query_params.get("view") else "attachment"
    return Response(data, media_type=mt, headers={"Content-Disposition": f'{disp}; filename="{name}"'})


# ------------------------------------------------------------------ buyer portal

@app.get("/client", response_class=HTMLResponse)
def client(request: Request):
    u = request.session["user"]
    if u["role"] != "client":
        return RedirectResponse("/overview", status_code=303)
    with db.connect() as con:
        items = dashboard.client_view(con, u["customer"])
        maker = Profile(con).self_name or ""
    return render(request, "client.html", "client", "My products", items=items, maker=maker, slug=request.state.company)


# ------------------------------------------------------------------ machine-readable passport (public); agents use the MCP server

@app.get("/api/dpp/{pn}")
def api_dpp(pn: str):
    with db.connect() as con:
        d = analysis.dpp(con, pn)
    return {"product": pn, "fields": [{
        "field": f["key"], "label_en": f["en"], "label_fr": f["fr"], "status": f["status"],
        "value": f["value"] if f["status"] not in ("conflict", "gap") else None,
        "sources": [{"fact_id": s["id"], "doc": s["doc_id"], "page": s["page"]} for s in f["sources"]]} for f in d["fields"]]}
