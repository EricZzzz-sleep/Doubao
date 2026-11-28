"""Review UI + passport + JSON API. Run: uvicorn avon.web.app:app --reload"""
import io
import json
import mimetypes
from datetime import datetime
from pathlib import Path

import qrcode
import qrcode.image.svg
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from .. import analysis, db, rules
from ..config import PUBLIC_BASE_URL
from ..ingest import file_path

HERE = Path(__file__).parent
app = FastAPI(title="Avonbrook trade evidence", version="0.1")
tpl = Jinja2Templates(directory=str(HERE / "templates"))
SEV_ORDER = "CASE severity WHEN 'blocker' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END"


def _fact_map(con, ids):
    if not ids:
        return {}
    q = f"SELECT * FROM facts WHERE id IN ({','.join('?' * len(ids))})"
    return {r["id"]: dict(r) for r in con.execute(q, ids)}


def _flags(con, product=None, status=None):
    q, a = "SELECT * FROM flags WHERE 1=1", []
    if product:
        q += " AND (product=? OR product IS NULL AND subject IN (SELECT supplier FROM bom_lines WHERE product=?))"
        a += [product, product]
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
        ctx["open_blockers"] = con.execute(
            "SELECT COUNT(*) FROM flags WHERE severity='blocker' AND status='open'").fetchone()[0]
    return tpl.TemplateResponse(request, name, ctx)


# ------------------------------------------------------------------ pages

@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    with db.connect() as con:
        docs = [dict(r) for r in con.execute(
            "SELECT status, COUNT(*) n FROM documents GROUP BY status ORDER BY n DESC")]
        types = [dict(r) for r in con.execute(
            "SELECT doc_type, COUNT(*) n FROM documents WHERE status='relevant' GROUP BY doc_type ORDER BY n DESC")]
        langs = [dict(r) for r in con.execute(
            "SELECT language, COUNT(*) n FROM documents WHERE status='relevant' GROUP BY language ORDER BY n DESC")]
        sev = {r["severity"]: r["n"] for r in con.execute(
            "SELECT severity, COUNT(*) n FROM flags WHERE status='open' GROUP BY severity")}
        n_facts = con.execute("SELECT COUNT(*) FROM facts").fetchone()[0]
        verified = con.execute("SELECT COUNT(*) FROM facts WHERE status='verified'").fetchone()[0]
        ocr = con.execute("SELECT COUNT(*) FROM documents WHERE text_method='ocr'").fetchone()[0]
        products = {pn: analysis.cusma_analysis(con, pn) for pn in rules.cusma_products(con)}
        blockers = _flags(con, status="open")[:7]
    return render(request, "home.html", docs=docs, types=types, langs=langs, sev=sev, n_facts=n_facts,
                  verified=verified, ocr=ocr, products=products, blockers=[b for b in blockers if b["severity"] == "blocker"])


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
            pages = [(1, "[Withheld: marked sensitive. Not processed or shown.]")]
        else:
            pages = [(r["page"], r["text"]) for r in con.execute(
                "SELECT page, text FROM pages WHERE doc_id=? ORDER BY page", (id,))]
        fs = [dict(r) for r in con.execute("SELECT * FROM facts WHERE doc_id=? ORDER BY page, id", (id,))]
    return render(request, "doc.html", d=dict(d), pages=pages, facts=fs, q=q, page=page,
                  is_image=id.lower().endswith((".jpg", ".jpeg", ".png")), is_pdf=id.lower().endswith(".pdf"))


@app.get("/raw")
def raw(id: str):
    with db.connect() as con:
        d = con.execute("SELECT status FROM documents WHERE id=?", (id,)).fetchone()
    if not d or d["status"] == "sensitive":
        raise HTTPException(404)
    p = file_path(id)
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
def review_flag(key: str = Form(...), decision: str = Form(...), note: str = Form(""),
                reviewer: str = Form("reviewer"), back: str = Form("/flags")):
    now = datetime.now().isoformat(timespec="seconds")
    with db.connect() as con:
        con.execute("UPDATE flags SET status=?, reviewer=?, note=?, reviewed_at=? WHERE key=?",
                    (decision, reviewer, note, now, key))
    db.save_review("flags", key, decision, reviewer, note, now)
    return RedirectResponse(back, status_code=303)


@app.post("/facts/review")
def review_fact(id: int = Form(...), decision: str = Form(...), note: str = Form(""),
                reviewer: str = Form("reviewer"), back: str = Form("/")):
    now = datetime.now().isoformat(timespec="seconds")
    with db.connect() as con:
        r = con.execute("SELECT key FROM facts WHERE id=?", (id,)).fetchone()
        if not r:
            raise HTTPException(404)
        con.execute("UPDATE facts SET status=?, reviewer=?, note=?, reviewed_at=? WHERE id=?",
                    (decision, reviewer, note, now, id))
        db.save_review("facts", r["key"], decision, reviewer, note, now)
        rules.run(con, verbose=False)  # flags depend on facts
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


def _certificate(con):
    cert = "CERT:APW-CUSMA-2026-01"
    pns = rules.cusma_products(con)
    a = {pn: analysis.cusma_analysis(con, pn) for pn in pns}
    open_blockers = [f for pn in pns for f in _flags(con, pn, "open") if f["severity"] == "blocker"]
    open_blockers += [f for f in _flags(con, None, "open") if f["severity"] == "blocker" and f["product"] is None]
    seen, blockers = set(), []
    for f in open_blockers:
        if f["key"] not in seen and not f["key"].startswith("dpp:"):
            seen.add(f["key"]); blockers.append(f)
    g = lambda s, k: (db.facts(con, s, k) or [{"value": "—"}])[0]
    elements = [
        ("1. Certifier", "Exporter and producer: name, title, address, phone, email of the person taking responsibility",
         g(cert, "certifier")["value"] + " — consider a trained certifier (sales signed without an evidence file)"),
        ("2. Exporter", "Avonbrook Precision Works (Example) Inc., 77 Millrace Industrial Road, Stratford, ON", None),
        ("3. Producer", "Same as exporter", None),
        ("4. Importer", g(cert, "importer")["value"], None),
        ("5. Description of goods", "; ".join(f"{pn} {a[pn]['product']['name']} ({a[pn]['product']['customer_pn']})"
                                              for pn in pns), None),
        ("6. HS classification (6-digit)", "; ".join(
            f"{pn}: suggested {a[pn]['hs'][0]['code']} (to confirm)" for pn in pns), None),
        ("7. Origin criterion", "; ".join(
            f"{pn}: pending — RVC {a[pn]['rvc_tv'][0]}–{a[pn]['rvc_tv'][1]} % TV; tariff shift indicative" for pn in pns),
         None),
        ("8. Blanket period", f"{g(cert, 'blanket_from')['value']} to {g(cert, 'blanket_to')['value']}",
         "Supporting supplier certifications end 2026-12-31: shorten or plan renewals"),
        ("9. Authorized signature and date", "Pending human sign-off", None),
    ]
    return {"elements": elements, "blockers": blockers, "products": a, "ready": not blockers}


@app.get("/certificate", response_class=HTMLResponse)
def certificate(request: Request):
    with db.connect() as con:
        c = _certificate(con)
    return render(request, "certificate.html", c=c)


def _qr_svg(url):
    img = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, box_size=8)
    buf = io.BytesIO(); img.save(buf)
    return buf.getvalue().decode()


@app.get("/dpp/{pn}", response_class=HTMLResponse)
def passport(request: Request, pn: str, lang: str = "en", view: str = "public"):
    if pn != "AMB-230":
        raise HTTPException(404, "Passport implemented for AMB-230")
    with db.connect() as con:
        d = analysis.dpp(con, pn)
        dpp_flags = {f["subject"][4:]: f for f in _flags(con, pn) if f["subject"].startswith("DPP:")}
    url = f"{PUBLIC_BASE_URL}/dpp/{pn}?lang={lang}"
    lang = lang if lang in DPP_TEXT else "en"
    return render(request, "dpp.html", d=d, lang=lang, view=view, qr=_qr_svg(url), url=url, dpp_flags=dpp_flags,
                  T=DPP_TEXT[lang])


DPP_TEXT = {
    "en": {"title": "Digital Product Passport", "status": "Status", "pending": "Pending verification",
           "src": "Sources", "lots": "Aluminium lots", "draft": "Internal draft said",
           "internal": "Internal review view", "public": "Buyer view"},
    "fr": {"title": "Passeport numérique de produit", "status": "Statut", "pending": "Vérification en cours",
           "src": "Sources", "lots": "Lots d'aluminium", "draft": "Le brouillon interne indiquait",
           "internal": "Vue de révision interne", "public": "Vue acheteur"},
}


# ------------------------------------------------------------------ JSON API (front door for agents)

@app.get("/api/products")
def api_products():
    with db.connect() as con:
        return [dict(r) for r in con.execute("SELECT * FROM products")]


@app.get("/api/products/{pn}/origin")
def api_origin(pn: str):
    with db.connect() as con:
        a = analysis.cusma_analysis(con, pn)
    return {
        "product": pn, "as_of": a["as_of"],
        "regional_value_content_tv_pct": {"worst": a["rvc_tv"][0], "best": a["rvc_tv"][1]},
        "regional_value_content_nc_pct_approx": {"worst": a["rvc_nc"][0], "best": a["rvc_nc"][1]},
        "hs_suggestions": [{k: v for k, v in h.items() if k != "fact"} for h in a["hs"]],
        "inputs": [{
            "input": l["input_pn"], "description": l["description"], "supplier": l["supplier"],
            "value_cad": l["ext_cost"], "status": l["origin"]["status"], "countries": l["origin"]["countries"],
            "notes": l["origin"]["notes"],
            "evidence": [{"fact_id": e["id"], "value": e["value"], "doc": e["doc_id"], "page": e["page"],
                          "verified": e["status"] == "verified"} for e in l["origin"]["evidence"]],
        } for l in a["lines"]],
        "disclaimer": "Evidence summary, not a legal origin determination.",
    }


@app.get("/api/flags")
def api_flags(status: str = "open", product: str | None = None):
    with db.connect() as con:
        return [{k: v for k, v in f.items()} for f in _flags(con, product, None if status == "all" else status)]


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
def api_certificate():
    with db.connect() as con:
        c = _certificate(con)
    return {"ready": c["ready"], "elements": [{"element": e[0], "value": e[1], "note": e[2]} for e in c["elements"]],
            "blockers": [{"key": b["key"], "title": b["title"]} for b in c["blockers"]]}
