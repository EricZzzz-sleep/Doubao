"""The paperwork a manufacturer actually hands over, built from the same evidence as the web pages.

  certificate_pdf  CUSMA certification of origin (the nine minimum data elements) + where each value came from
  passport_pdf     EU Digital Product Passport for a buyer, every field with its source
  evidence_pack    zip: the PDF, a proof list (CSV) and copies of the source documents

Anything with an open must-fix problem is stamped DRAFT and lists what is missing. English or French.
"""
import csv
import io
import json
import re
import zipfile
from datetime import date, datetime, timedelta

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from . import analysis, config
from .ingest import file_path
from .profile import Profile

INDIGO, INK, GREY, LINE = colors.HexColor("#4f46e5"), colors.HexColor("#161a33"), colors.HexColor("#5b6078"), colors.HexColor("#e5e7ef")
RED, RED_BG, GREEN, GREEN_BG = colors.HexColor("#991b1b"), colors.HexColor("#fee2e2"), colors.HexColor("#166534"), colors.HexColor("#dcfce7")

T = {
    "en": {"cert": "CUSMA / USMCA certification of origin", "pass": "Digital Product Passport",
           "elements": ["1. Certifier", "2. Exporter", "3. Producer", "4. Importer", "5. Description of goods",
                        "6. HS tariff classification (6 digits)", "7. Origin criterion", "8. Blanket period",
                        "9. Authorized signature and date"],
           "draft": "DRAFT — NOT READY TO SIGN", "ready": "Ready to sign: the evidence on file supports every value.",
           "missing": "Still missing before this can be signed", "proof": "Where each value comes from",
           "part": "Part", "supplier": "Supplier", "share": "Share of cost", "madein": "Made in", "source": "Source document",
           "field": "Field", "value": "Value", "status": "Status", "same": "Same as exporter",
           "pending": "To be decided once the missing proof is in", "suggest": "suggested — a customs broker confirms",
           "sign": "Signature: ______________________   Name: ______________________   Date: ____________",
           "statement": "I certify that the goods described in this document qualify as originating and the "
                        "information contained in this document is true and accurate. I assume responsibility for "
                        "proving such representations and agree to maintain and present upon request or to make "
                        "available during a verification visit, documentation necessary to support this certification.",
           "prepared": "Prepared by TradeReady from the company's own documents on", "notlegal":
           "This is an evidence summary to support the certifier. It is not a legal origin decision.",
           "ok": "Proven", "unknown": "Not proven", "outside": "Outside North America", "mixed": "Depends on the batch",
           "evidence": "Proven", "needs_review": "To check", "conflict": "Wrong in the draft", "gap": "Missing",
           "scan": "Scan the QR code on the product for the live version."},
    "fr": {"cert": "Certification d’origine ACEUM / CUSMA", "pass": "Passeport numérique de produit",
           "elements": ["1. Certificateur", "2. Exportateur", "3. Producteur", "4. Importateur", "5. Description des marchandises",
                        "6. Classement tarifaire SH (6 chiffres)", "7. Critère d’origine", "8. Période globale",
                        "9. Signature autorisée et date"],
           "draft": "BROUILLON — NE PAS SIGNER", "ready": "Prêt à signer : les preuves au dossier appuient chaque valeur.",
           "missing": "À régler avant de pouvoir signer", "proof": "D’où vient chaque valeur",
           "part": "Pièce", "supplier": "Fournisseur", "share": "Part du coût", "madein": "Fabriqué en", "source": "Document source",
           "field": "Champ", "value": "Valeur", "status": "Statut", "same": "Identique à l’exportateur",
           "pending": "À déterminer quand les preuves manquantes seront reçues", "suggest": "suggéré — à confirmer par un courtier en douane",
           "sign": "Signature : ____________________   Nom : ____________________   Date : ___________",
           "statement": "J’atteste que les marchandises décrites dans le présent document sont admissibles à titre de "
                        "produits originaires et que les renseignements qu’il contient sont exacts. J’assume la "
                        "responsabilité d’en faire la preuve et m’engage à conserver et à présenter sur demande les "
                        "documents nécessaires à l’appui de cette certification.",
           "prepared": "Préparé par TradeReady à partir des documents de l’entreprise le", "notlegal":
           "Résumé des preuves pour appuyer le certificateur. Il ne s’agit pas d’une décision juridique sur l’origine.",
           "ok": "Prouvé", "unknown": "Non prouvé", "outside": "Hors Amérique du Nord", "mixed": "Selon le lot",
           "evidence": "Prouvé", "needs_review": "À vérifier", "conflict": "Erroné dans le brouillon", "gap": "Manquant",
           "scan": "Scannez le code QR sur le produit pour la version à jour."},
}
COUNTRY = {"en": {"CA": "Canada", "US": "United States", "MX": "Mexico"},
           "fr": {"CA": "Canada", "US": "États-Unis", "MX": "Mexique"}}


def _styles():
    base = ParagraphStyle("b", fontName="Helvetica", fontSize=9.5, leading=13, textColor=INK)
    return {"b": base, "s": ParagraphStyle("s", parent=base, fontSize=8, leading=10.5, textColor=GREY),
            "h1": ParagraphStyle("h1", parent=base, fontName="Helvetica-Bold", fontSize=18, leading=22, spaceAfter=4),
            "h2": ParagraphStyle("h2", parent=base, fontName="Helvetica-Bold", fontSize=11.5, leading=15, spaceBefore=10, spaceAfter=5),
            "k": ParagraphStyle("k", parent=base, fontName="Helvetica-Bold", fontSize=9),
            "r": ParagraphStyle("r", parent=base, fontSize=8, textColor=GREY, alignment=TA_RIGHT)}


def _esc(t):
    return (str(t if t is not None else "—")).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _doc(buf, draft):
    def deco(c, d):
        c.saveState()
        c.setFillColor(INDIGO); c.rect(0, letter[1] - 8, letter[0], 8, stroke=0, fill=1)
        c.setFont("Helvetica", 7.5); c.setFillColor(GREY)
        c.drawString(18 * mm, 10 * mm, "TradeReady")
        c.drawRightString(letter[0] - 18 * mm, 10 * mm, f"{d.page}")
        if draft:
            c.setFillColor(colors.Color(.94, .27, .27, alpha=.10)); c.setFont("Helvetica-Bold", 70)
            c.translate(letter[0] / 2, letter[1] / 2); c.rotate(35); c.drawCentredString(0, 0, "DRAFT")
        c.restoreState()
    doc = SimpleDocTemplate(buf, pagesize=letter, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm, bottomMargin=18 * mm)
    return doc, deco


def _grid(rows, widths, head=True):
    t = Table(rows, colWidths=widths, repeatRows=1 if head else 0)
    st = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), .5, LINE),
          ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]
    if head:
        st += [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f3f4ff"))]
    t.setStyle(TableStyle(st))
    return t


def _banner(text, good, S):
    t = Table([[Paragraph(f"<b>{_esc(text)}</b>", ParagraphStyle("x", parent=S["b"], textColor=GREEN if good else RED))]],
              colWidths=[174 * mm])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), GREEN_BG if good else RED_BG),
                           ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                           ("LEFTPADDING", (0, 0), (-1, -1), 10)]))
    return t


def _src(f):
    if not f:
        return ""
    return f"{f['doc_id'].rsplit('/', 1)[-1]}" + (f", p. {f['page']}" if f.get("page") and f["page"] > 1 else "")


def open_blockers(con, pn):
    rows = con.execute("SELECT key, title, recommendation, product FROM flags WHERE status='open' AND severity='blocker' "
                       "AND (product=? OR product IS NULL)", (pn,)).fetchall()
    trade = pn in analysis.trade_products(con)
    return [dict(r) for r in rows if (trade and not r["key"].startswith("dpp:")) or (not trade and r["product"] == pn)]


def _signer(text):
    t = re.sub(r"^\s*(exporter|producer|importer)[^.]*\.\s*", "", text or "", flags=re.I)
    return t.strip() or None


# ------------------------------------------------------------------ CUSMA certification of origin

def certificate_data(con, pn, lang="en"):
    L, prof = T[lang], Profile(con)
    a = analysis.cusma_analysis(con, pn)
    p = a["product"]
    cert = next((c for c in analysis.outgoing_certs(con).values() if pn in c["covers"]), None)
    start = date.fromisoformat(config.AS_OF)
    period = (cert["valid_from"], cert["valid_to"]) if cert else (start.isoformat(), (start + timedelta(days=364)).isoformat())
    blockers = open_blockers(con, pn)
    lo, hi = a["rvc_tv"]
    hs = a["hs"][0] if a["hs"] else None
    origin = (L["pending"] + f" (RVC {lo}–{hi} %)") if blockers else ("B" + f" (RVC {lo}–{hi} %)")
    imp = cert["importer"] if cert else p.get("customer")
    values = [
        _signer(cert["certifier"]) if cert and cert.get("certifier") else "________________",
        f"{prof.self_name}, {COUNTRY[lang].get(prof.self_country, prof.self_country)}",
        L["same"],
        f"{imp}, {COUNTRY[lang].get(p.get('customer_country'), p.get('customer_country') or '')}",
        f"{p.get('name')} — {pn}" + (f" (customer part {p['customer_pn']})" if p.get("customer_pn") else ""),
        f"{hs['code']} — {hs['label']} ({L['suggest']})" if hs else "________",
        origin,
        f"{period[0]} → {period[1]}",
        L["sign"],
    ]
    proof = []
    for l in a["lines"]:
        if l["consumable"]:
            continue
        o = l["origin"]
        st = {"originating": "ok", "non_originating": "outside"}.get(o["status"], o["status"])
        proof.append({"part": l["description"], "code": l["input_pn"], "supplier": prof.short(l["supplier"]) if l["supplier"] else "",
                      "share": f"{100 * (l['ext_cost'] or 0) / a['material_total']:.0f} %" if a["material_total"] else "",
                      "made_in": ", ".join(o["countries"]) or "?", "status": L.get(st, st),
                      "sources": [_src(e) for e in o["evidence"][:2]] or ["—"], "facts": o["evidence"][:3]})
    return {"pn": pn, "product": p, "values": values, "blockers": blockers, "proof": proof, "rvc": (lo, hi), "hs": hs,
            "period": period, "importer": imp}


def certificate_pdf(con, pn, lang="en"):
    L, S = T[lang], _styles()
    d = certificate_data(con, pn, lang)
    buf = io.BytesIO()
    doc, deco = _doc(buf, bool(d["blockers"]))
    out = [Paragraph(_esc(L["cert"]), S["h1"]),
           Paragraph(f"{_esc(d['product'].get('name'))} · {pn}", S["s"]), Spacer(1, 8)]
    out.append(_banner(L["draft"] if d["blockers"] else L["ready"], not d["blockers"], S))
    out.append(Spacer(1, 8))
    out.append(_grid([[Paragraph(f"<b>{_esc(k)}</b>", S["k"]), Paragraph(_esc(v), S["b"])]
                      for k, v in zip(L["elements"], d["values"])], [58 * mm, 116 * mm], head=False))
    out += [Spacer(1, 6), Paragraph(_esc(L["statement"]), S["s"])]
    if d["blockers"]:
        out.append(Paragraph(_esc(L["missing"]), S["h2"]))
        out += [Paragraph(f"• <b>{_esc(b['title'])}</b> — {_esc(b['recommendation'])}", S["b"]) for b in d["blockers"]]
    out.append(Paragraph(_esc(L["proof"]), S["h2"]))
    rows = [[Paragraph(f"<b>{x}</b>", S["s"]) for x in (L["part"], L["supplier"], L["share"], L["madein"], L["source"])]]
    for r in d["proof"]:
        rows.append([Paragraph(f"{_esc(r['part'])}<br/><font color='#8b90a6'>{_esc(r['code'])}</font>", S["s"]),
                     Paragraph(_esc(r["supplier"]), S["s"]), Paragraph(_esc(r["share"]), S["s"]),
                     Paragraph(f"{_esc(r['made_in'])}<br/><b>{_esc(r['status'])}</b>", S["s"]),
                     Paragraph("<br/>".join(_esc(s) for s in r["sources"]), S["s"])])
    out.append(_grid(rows, [52 * mm, 30 * mm, 18 * mm, 30 * mm, 44 * mm]))
    out += [Spacer(1, 10), Paragraph(f"{_esc(L['prepared'])} {datetime.now():%Y-%m-%d}. {_esc(L['notlegal'])}", S["s"])]
    doc.build(out, onFirstPage=deco, onLaterPages=deco)
    return buf.getvalue()


# ------------------------------------------------------------------ Digital Product Passport

def passport_pdf(con, pn, lang="en", url=None):
    L, S = T[lang], _styles()
    d = analysis.dpp(con, pn)
    blockers = open_blockers(con, pn)
    buf = io.BytesIO()
    doc, deco = _doc(buf, bool(blockers))
    p = analysis.product(con, pn) or {}
    out = [Paragraph(_esc(L["pass"]), S["h1"]), Paragraph(f"{_esc(p.get('name'))} · {pn} · {_esc(Profile(con).self_name)}", S["s"]),
           Spacer(1, 8), _banner(L["draft"] if blockers else L["ready"], not blockers, S), Spacer(1, 8)]
    rows = [[Paragraph(f"<b>{x}</b>", S["s"]) for x in (L["field"], L["value"], L["status"], L["source"])]]
    for f in d["fields"]:
        val = f["value"] if f["status"] not in ("conflict", "gap") else "—"
        rows.append([Paragraph(f"<b>{_esc(f[lang] if lang in f else f['en'])}</b>", S["s"]), Paragraph(_esc(val), S["s"]),
                     Paragraph(_esc(L.get(f["status"], f["status"])), S["s"]),
                     Paragraph("<br/>".join(_esc(_src(s)) for s in f["sources"][:2]) or "—", S["s"])])
    out.append(_grid(rows, [44 * mm, 70 * mm, 22 * mm, 38 * mm]))
    if blockers:
        out.append(Paragraph(_esc(L["missing"]), S["h2"]))
        out += [Paragraph(f"• <b>{_esc(b['title'])}</b> — {_esc(b['recommendation'])}", S["b"]) for b in blockers]
    if url:
        from reportlab.graphics.barcode.qr import QrCodeWidget
        from reportlab.graphics.shapes import Drawing
        w = QrCodeWidget(url); x0, y0, x1, y1 = w.getBounds(); size = 26 * mm
        qr = Drawing(size, size, transform=[size / (x1 - x0), 0, 0, size / (y1 - y0), 0, 0]); qr.add(w)
        t = Table([[qr, Paragraph(f"{_esc(L['scan'])}<br/><font color='#4f46e5'>{_esc(url)}</font>", S["s"])]],
                  colWidths=[30 * mm, 144 * mm])
        t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
        out += [Spacer(1, 10), KeepTogether(t)]
    out += [Spacer(1, 10), Paragraph(f"{_esc(L['prepared'])} {datetime.now():%Y-%m-%d}.", S["s"])]
    doc.build(out, onFirstPage=deco, onLaterPages=deco)
    return buf.getvalue()


def passport_json(con, pn):
    d = analysis.dpp(con, pn)
    return {"product": pn, "manufacturer": Profile(con).self_name, "generated": datetime.now().isoformat(timespec="seconds"),
            "fields": [{"field": f["key"], "label_en": f["en"], "label_fr": f["fr"], "status": f["status"],
                        "value": f["value"] if f["status"] not in ("conflict", "gap") else None,
                        "sources": [{"document": s["doc_id"], "page": s["page"], "quote": (s.get("snippet") or "")[:200]}
                                    for s in f["sources"]]} for f in d["fields"]]}


# ------------------------------------------------------------------ proof pack

def evidence_pack(con, pn, lang="en", **kw):
    trade = pn in analysis.trade_products(con)
    rows, docs = [], set()
    if trade:
        for r in certificate_data(con, pn, lang)["proof"]:
            for f in r["facts"] or [None]:
                rows.append([r["part"], r["code"], r["supplier"], r["made_in"], r["status"],
                             f["doc_id"] if f else "", f["page"] if f else "", (f["snippet"] or "")[:300] if f else ""])
                if f:
                    docs.add(f["doc_id"])
        head = ["part", "part_code", "supplier", "made_in", "status", "document", "page", "quote"]
        main = ("certificate", certificate_pdf(con, pn, lang))
    else:
        for f in analysis.dpp(con, pn)["fields"]:
            for s in f["sources"][:3] or [None]:
                rows.append([f["en"], f["value"], f["status"], s["doc_id"] if s else "", s["page"] if s else "",
                             (s.get("snippet") or "")[:300] if s else ""])
                if s:
                    docs.add(s["doc_id"])
        head = ["field", "value", "status", "document", "page", "quote"]
        main = ("passport", passport_pdf(con, pn, lang, **kw))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{pn}_{main[0]}_{lang}.pdf", main[1])
        csv_buf = io.StringIO(); w = csv.writer(csv_buf); w.writerow(head); w.writerows(rows)
        z.writestr(f"{pn}_proof_list.csv", csv_buf.getvalue())
        if not trade:
            z.writestr(f"{pn}_passport.json", json.dumps(passport_json(con, pn), indent=2, ensure_ascii=False))
        sensitive = {r["id"] for r in con.execute("SELECT id FROM documents WHERE status='sensitive'")}
        for doc_id in sorted(docs - sensitive):
            p = file_path(doc_id)
            if p.exists():
                z.write(p, "source_documents/" + doc_id)
        z.writestr("README.txt", f"Proof pack for {pn}, made by TradeReady on {datetime.now():%Y-%m-%d}.\n"
                                 "The PDF is what you send. The proof list shows which document backs each value.\n"
                                 "source_documents/ holds copies of those documents (when available).\n")
    return buf.getvalue()


def export_rows(con):
    """One row per product for the Export page."""
    out = []
    for pn in analysis.trade_products(con) + analysis.passport_products(con):
        p = analysis.product(con, pn) or {}
        out.append({"pn": pn, "name": p.get("name"), "customer": Profile(con).short(p.get("customer")),
                    "country": p.get("customer_country"), "kind": "trade" if pn in analysis.trade_products(con) else "passport",
                    "blockers": open_blockers(con, pn)})
    return out
