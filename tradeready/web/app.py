"""Review UI, certificates, passports, AI assistant and JSON API, for whichever company folder was built.

Run:  uvicorn tradeready.web.app:app --reload        (TR_DATA=/path/to/folder to pick a company)
"""
import io
import json
import mimetypes
from datetime import datetime
from pathlib import Path

import qrcode
import qrcode.image.svg
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from starlette.middleware.sessions import SessionMiddleware

from .. import analysis, auth, config, dashboard, db, llm, rules
from ..ingest import file_path
from ..profile import Profile

HERE = Path(__file__).parent
app = FastAPI(title="TradeReady: trade evidence for small manufacturers", version="0.3")
tpl = Jinja2Templates(directory=str(HERE / "templates"))
GITHUB = "https://github.com/EricZzzz-sleep/doubao"


# ------------------------------------------------------------------ access control
# public: landing, login, buyer view of passports (QR codes)  ·  client: their portal  ·  admin: everything

def _default_company():
    cs = auth.companies()
    want = config.DATA_DIR.name.lower()
    for slug, c in cs.items():
        if Path(c["data"]).name.lower() == want:
            return slug
    return next(iter(cs), None)


def _is_public(request: Request) -> bool:
    p = request.url.path
    if p in ("/", "/login", "/logout", "/health", "/favicon.ico"):
        return True
    if p.startswith("/dpp/") and request.query_params.get("view", "public") != "internal":
        return True
    return p.startswith("/api/dpp/")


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
SEV_ORDER = "CASE severity WHEN 'blocker' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END"


def _fact_map(con, ids):
    if not ids:
        return {}
    return {r["id"]: dict(r) for r in con.execute(f"SELECT * FROM facts WHERE id IN ({','.join('?' * len(ids))})", ids)}


def _flags(con, product=None, status=None):
    q, a = "SELECT * FROM flags WHERE 1=1", []
    if product:
        q += " AND product=?"; a.append(product)
    if status:
        q += " AND status=?"; a.append(status)
    out = []
    for r in con.execute(q + f" ORDER BY {SEV_ORDER}, key", a):
        d = dict(r)
        d["evidence"] = list(_fact_map(con, json.loads(d["evidence"] or "[]")).values())
        out.append(d)
    return out


def render(request, name, **ctx):
    with db.connect() as con:
        prof = Profile(con)
        ctx.update(user=request.session.get("user"), companies=auth.companies(), current=request.state.company,
                   github=GITHUB,
            open_blockers=con.execute("SELECT COUNT(*) FROM flags WHERE severity='blocker' AND status='open'").fetchone()[0],
            nav_trade=analysis.trade_products(con), nav_dpp=analysis.passport_products(con),
            nav_certs=list(analysis.outgoing_certs(con)), company=prof.self_name or config.DATA_DIR.name,
            short=prof.short, ai=llm.available(), agreement=analysis.agreement()[0])
    return tpl.TemplateResponse(request, name, ctx)


# ------------------------------------------------------------------ pages

@app.get("/", response_class=HTMLResponse)
def landing(request: Request):
    cs = auth.companies()
    return tpl.TemplateResponse(request, "landing.html", {
        "user": request.session.get("user"), "companies": cs, "github": GITHUB,
        "accounts": auth.demo_accounts_for_display(), "ai": llm.available(),
        "passports": _public_passports(cs)})


def _public_passports(cs):
    out = []
    for slug, c in cs.items():
        db_path = config.OUT_DIR / f"{slug}.sqlite"
        if db_path.exists():
            with db.connect(db_path) as con:
                for r in con.execute("SELECT pn, customer_country FROM products"):
                    if r["customer_country"] in analysis.EU:
                        out.append({"slug": slug, "pn": r["pn"], "company": c["name"]})
    return out


@app.get("/health")
def health():
    return {"ok": True, "companies": list(auth.companies())}


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "", error: str = ""):
    return tpl.TemplateResponse(request, "login.html", {"next": next, "error": error, "user": None,
                                                        "accounts": auth.demo_accounts_for_display(), "github": GITHUB})


@app.post("/login")
def login(request: Request, email: str = Form(...), password: str = Form(...), next: str = Form("")):
    u = auth.authenticate(email, password)
    if not u:
        return RedirectResponse("/login?error=1", status_code=303)
    request.session["user"] = u
    if u["role"] == "client":
        return RedirectResponse("/client", status_code=303)
    return RedirectResponse(next if next.startswith("/") and next not in ("/login", "/") else "/dashboard",
                            status_code=303)


@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/", status_code=303)


@app.get("/switch")
def switch(request: Request, company: str):
    if company in auth.companies():
        request.session["company"] = company
    return RedirectResponse("/dashboard", status_code=303)


@app.get("/dashboard", response_class=HTMLResponse)
def dash(request: Request):
    with db.connect() as con:
        s = dashboard.admin_stats(con)
        nxt = [f for f in _flags(con, status="open") if f["severity"] == "blocker"][:5]
    for p in s["products"]:
        if p["kind"] == "trade":
            p["bar"] = dashboard.svg_bar(p["segs"], p["total"])
    return render(request, "dashboard.html", s=s, labels=dashboard.STATUS_LABEL, colors=dashboard.STATUS_COLOR, next=nxt,
                  config_as_of=config.AS_OF)


@app.get("/client", response_class=HTMLResponse)
def client(request: Request):
    u = request.session["user"]
    if u["role"] != "client":
        return RedirectResponse("/dashboard", status_code=303)
    with db.connect() as con:
        items = dashboard.client_view(con, u["customer"])
        maker = Profile(con).self_name
    return tpl.TemplateResponse(request, "client.html", {"user": u, "items": items, "maker": maker,
                                                         "github": GITHUB, "slug": request.state.company})


@app.get("/admin", response_class=HTMLResponse)
def home(request: Request):
    with db.connect() as con:
        docs = [dict(r) for r in con.execute("SELECT status, COUNT(*) n FROM documents GROUP BY status ORDER BY n DESC")]
        types = [dict(r) for r in con.execute(
            "SELECT doc_type, COUNT(*) n FROM documents WHERE status='relevant' GROUP BY doc_type ORDER BY n DESC")]
        langs = [dict(r) for r in con.execute(
            "SELECT language, COUNT(*) n FROM documents WHERE status='relevant' GROUP BY language ORDER BY n DESC")]
        sev = {r["severity"]: r["n"] for r in con.execute(
            "SELECT severity, COUNT(*) n FROM flags WHERE status='open' GROUP BY severity")}
        n_facts = con.execute("SELECT COUNT(*) FROM facts").fetchone()[0]
        n_ai = con.execute("SELECT COUNT(*) FROM facts WHERE method='llm'").fetchone()[0]
        verified = con.execute("SELECT COUNT(*) FROM facts WHERE status='verified'").fetchone()[0]
        ocr = con.execute("SELECT COUNT(*) FROM documents WHERE text_method='ocr'").fetchone()[0]
        parties = [dict(r) for r in con.execute("SELECT role, COUNT(*) n FROM parties GROUP BY role")]
        trade = {pn: analysis.cusma_analysis(con, pn) for pn in analysis.trade_products(con)}
        dpps = [analysis.product(con, pn) for pn in analysis.passport_products(con)]
        blockers = [f for f in _flags(con, status="open") if f["severity"] == "blocker"]
    return render(request, "home.html", docs=docs, types=types, langs=langs, sev=sev, n_facts=n_facts, n_ai=n_ai,
                  verified=verified, ocr=ocr, parties=parties, products=trade, dpps=dpps, blockers=blockers)


@app.get("/documents", response_class=HTMLResponse)
def documents(request: Request, status: str | None = None):
    with db.connect() as con:
        q = "SELECT * FROM documents" + (" WHERE status=?" if status else "") + " ORDER BY id"
        rows = [dict(r) for r in con.execute(q, (status,) if status else ())]
        counts = {r["doc_id"]: r["n"] for r in con.execute("SELECT doc_id, COUNT(*) n FROM facts GROUP BY doc_id")}
    return render(request, "documents.html", rows=rows, counts=counts, status=status)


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
    return render(request, "doc.html", d=dict(d), pages=pages, facts=fs, q=q, page=page, has_file=has_file,
                  is_image=id.lower().endswith((".jpg", ".jpeg", ".png")), is_pdf=id.lower().endswith(".pdf"))


@app.get("/raw")
def raw(id: str):
    with db.connect() as con:
        d = con.execute("SELECT status FROM documents WHERE id=?", (id,)).fetchone()
    if not d or d["status"] == "sensitive":
        raise HTTPException(404)
    p = file_path(id)
    if not p.exists():  # hosted demo ships databases only, not the original files
        return HTMLResponse("<p style='font:14px system-ui;padding:20px'>The original file is not stored on this "
                            "hosted demo; its extracted text and facts are shown on the document page.</p>")
    return FileResponse(p, media_type=mimetypes.guess_type(p.name)[0] or "application/octet-stream")


@app.get("/product/{pn}", response_class=HTMLResponse)
def product(request: Request, pn: str):
    with db.connect() as con:
        if not analysis.product(con, pn):
            raise HTTPException(404)
        a = analysis.cusma_analysis(con, pn)
        flags = _flags(con, pn)
    return render(request, "product.html", a=a, flags=flags, pn=pn)


@app.get("/flags", response_class=HTMLResponse)
def flags(request: Request, status: str = "open", product: str | None = None):
    with db.connect() as con:
        rows = _flags(con, product, None if status == "all" else status)
    return render(request, "flags.html", rows=rows, status=status, product=product)


@app.post("/flags/review")
def review_flag(request: Request, key: str = Form(...), decision: str = Form(...), note: str = Form(""),
                reviewer: str = Form(""), back: str = Form("/flags")):
    reviewer = reviewer or request.session["user"]["email"]
    now = datetime.now().isoformat(timespec="seconds")
    with db.connect() as con:
        con.execute("UPDATE flags SET status=?, reviewer=?, note=?, reviewed_at=? WHERE key=?",
                    (decision, reviewer, note, now, key))
    db.save_review("flags", key, decision, reviewer, note, now)
    return RedirectResponse(back, status_code=303)


@app.get("/flags/explain", response_class=HTMLResponse)
def explain(request: Request, key: str):
    with db.connect() as con:
        f = _flags(con)
        f = next((x for x in f if x["key"] == key), None)
        if not f:
            raise HTTPException(404)
        try:
            out = llm.explain_flag(con, key)
        except Exception as e:
            out = {"error": str(e)}
    return render(request, "explain.html", f=f, out=out)


@app.post("/facts/review")
def review_fact(request: Request, id: int = Form(...), decision: str = Form(...), note: str = Form(""),
                reviewer: str = Form(""), back: str = Form("/")):
    reviewer = reviewer or request.session["user"]["email"]
    now = datetime.now().isoformat(timespec="seconds")
    with db.connect() as con:
        r = con.execute("SELECT key FROM facts WHERE id=?", (id,)).fetchone()
        if not r:
            raise HTTPException(404)
        con.execute("UPDATE facts SET status=?, reviewer=?, note=?, reviewed_at=? WHERE id=?",
                    (decision, reviewer, note, now, id))
        db.save_review("facts", r["key"], decision, reviewer, note, now)
        rules.run(con, verbose=False)
    return RedirectResponse(back, status_code=303)


@app.get("/fact/{fid}", response_class=HTMLResponse)
def fact(request: Request, fid: int):
    with db.connect() as con:
        f = con.execute("SELECT * FROM facts WHERE id=?", (fid,)).fetchone()
        if not f:
            raise HTTPException(404)
        related = [dict(r) for r in con.execute(
            "SELECT * FROM facts WHERE subject=? AND id!=? ORDER BY attribute", (f["subject"], fid))]
    return render(request, "fact.html", f=dict(f), related=related)


@app.get("/ask", response_class=HTMLResponse)
def ask_page(request: Request, q: str = ""):
    out = None
    if q:
        with db.connect() as con:
            try:
                out = llm.ask(con, q)
            except Exception as e:
                out = {"answer": f"AI not available: {e}", "facts": []}
    return render(request, "ask.html", q=q, out=out)


def _certificate(con, subject=None):
    certs = analysis.outgoing_certs(con)
    c = certs.get(subject) if subject else (next(iter(certs.values())) if certs else None)
    pns = c["covers"] if c else analysis.trade_products(con)
    a = {pn: analysis.cusma_analysis(con, pn) for pn in pns}
    blockers, seen = [], set()
    for f in [x for pn in pns for x in _flags(con, pn, "open")] + _flags(con, None, "open"):
        if f["severity"] == "blocker" and f["key"] not in seen and not f["key"].startswith("dpp:") and \
                (f["product"] in pns or f["product"] is None):
            seen.add(f["key"]); blockers.append(f)
    prof = Profile(con)
    importer = (c or {}).get("importer") or (a[pns[0]]["product"].get("customer") if pns else None)
    elements = [
        ("1. Certifier", (c or {}).get("certifier") or "Not chosen — should be someone who reviewed this evidence", None),
        ("2. Exporter", prof.self_name, None),
        ("3. Producer", "Same as exporter", None),
        ("4. Importer", importer, None),
        ("5. Description of goods", "; ".join(f"{pn} {a[pn]['product'].get('name') or ''} "
                                              f"({a[pn]['product'].get('customer_pn') or '-'})" for pn in pns), None),
        ("6. HS classification (6-digit)", "; ".join(
            f"{pn}: suggested {a[pn]['hs'][0]['code']} (to confirm)" for pn in pns if a[pn]["hs"]), None),
        ("7. Origin criterion", "; ".join(
            f"{pn}: pending — RVC {a[pn]['rvc_tv'][0]}–{a[pn]['rvc_tv'][1]} % TV" for pn in pns), None),
        ("8. Blanket period", f"{(c or {}).get('valid_from') or '?'} to {(c or {}).get('valid_to') or '?'}",
         "Check that supplier certifications cover the whole period"),
        ("9. Authorized signature and date", "Pending human sign-off", None),
    ]
    return {"elements": elements, "blockers": blockers, "products": a, "ready": not blockers, "cert": c}


@app.get("/certificate", response_class=HTMLResponse)
def certificate(request: Request, subject: str | None = None):
    with db.connect() as con:
        c = _certificate(con, subject)
    return render(request, "certificate.html", c=c)


def _qr_svg(url):
    img = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, box_size=8)
    buf = io.BytesIO(); img.save(buf)
    return buf.getvalue().decode()


DPP_TEXT = {
    "en": {"title": "Digital Product Passport", "status": "Status", "pending": "Pending verification",
           "src": "Sources", "lots": "Material lots", "draft": "Internal draft said",
           "internal": "Internal review view", "public": "Buyer view", "field": "Field", "value": "Value"},
    "fr": {"title": "Passeport numérique de produit", "status": "Statut", "pending": "Vérification en cours",
           "src": "Sources", "lots": "Lots de matière", "draft": "Le brouillon interne indiquait",
           "internal": "Vue de révision interne", "public": "Vue acheteur", "field": "Champ", "value": "Valeur"},
}


@app.get("/dpp/{pn}", response_class=HTMLResponse)
def passport(request: Request, pn: str, lang: str = "en", view: str = "public"):
    with db.connect() as con:
        if not analysis.product(con, pn):
            raise HTTPException(404)
        d = analysis.dpp(con, pn)
        dpp_flags = {f["subject"][4:]: f for f in _flags(con, pn) if f["subject"].startswith("DPP:")}
    lang = lang if lang in DPP_TEXT else "en"
    url = f"{config.PUBLIC_BASE_URL}/dpp/{pn}?lang={lang}"
    return render(request, "dpp.html", d=d, lang=lang, view=view, qr=_qr_svg(url), url=url, dpp_flags=dpp_flags,
                  T=DPP_TEXT[lang], pn=pn)


# ------------------------------------------------------------------ JSON API (front door for agents)

@app.get("/api/company")
def api_company():
    with db.connect() as con:
        prof = Profile(con)
        return {"company": prof.self_name, "country": prof.self_country,
                "parties": [dict(r) for r in con.execute("SELECT name, role, country FROM parties")],
                "trade_products": analysis.trade_products(con), "passport_products": analysis.passport_products(con)}


@app.get("/api/products")
def api_products():
    with db.connect() as con:
        return [dict(r) for r in con.execute("SELECT * FROM products")]


@app.get("/api/products/{pn}/origin")
def api_origin(pn: str):
    with db.connect() as con:
        a = analysis.cusma_analysis(con, pn)
    return {
        "product": pn, "as_of": a["as_of"], "agreement": a["agreement"],
        "regional_value_content_tv_pct": {"worst": a["rvc_tv"][0], "best": a["rvc_tv"][1]},
        "regional_value_content_nc_pct_approx": {"worst": a["rvc_nc"][0], "best": a["rvc_nc"][1]},
        "hs_suggestions": [{k: v for k, v in h.items() if k != "fact"} for h in a["hs"]],
        "inputs": [{
            "input": l["input_pn"], "description": l["description"], "supplier": l["supplier"],
            "value": l["ext_cost"], "status": l["origin"]["status"], "countries": l["origin"]["countries"],
            "notes": l["origin"]["notes"],
            "evidence": [{"fact_id": e["id"], "value": e["value"], "doc": e["doc_id"], "page": e["page"],
                          "verified": e["status"] == "verified"} for e in l["origin"]["evidence"]],
        } for l in a["lines"]],
        "disclaimer": "Evidence summary, not a legal origin determination.",
    }


@app.get("/api/flags")
def api_flags(status: str = "open", product: str | None = None):
    with db.connect() as con:
        return _flags(con, product, None if status == "all" else status)


@app.get("/api/facts/{fid}")
def api_fact(fid: int):
    with db.connect() as con:
        r = con.execute("SELECT * FROM facts WHERE id=?", (fid,)).fetchone()
    if not r:
        raise HTTPException(404)
    return dict(r)


@app.get("/api/dpp/{pn}")
def api_dpp(pn: str):
    with db.connect() as con:
        d = analysis.dpp(con, pn)
    return {"product": pn, "fields": [{
        "field": f["key"], "label_en": f["en"], "label_fr": f["fr"], "value": f["value"], "status": f["status"],
        "note": f["note"], "sources": [{"fact_id": s["id"], "doc": s["doc_id"], "page": s["page"]} for s in f["sources"]],
    } for f in d["fields"]]}


@app.get("/api/certificate")
def api_certificate(subject: str | None = None):
    with db.connect() as con:
        c = _certificate(con, subject)
    return {"ready": c["ready"], "elements": [{"element": e[0], "value": e[1], "note": e[2]} for e in c["elements"]],
            "blockers": [{"key": b["key"], "title": b["title"]} for b in c["blockers"]]}


@app.get("/api/ask")
def api_ask(q: str):
    with db.connect() as con:
        out = llm.ask(con, q)
    return {"answer": out.get("answer"), "confidence": out.get("confidence"),
            "citations": [{"fact_id": f["id"], "doc": f["doc_id"], "value": f["value"]} for f in out.get("facts", [])]}
