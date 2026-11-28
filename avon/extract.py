"""Step 3: pull typed facts out of the documents. Every fact keeps file, page, snippet and confidence.

Subjects used:
  product      AMB-220, AMB-230, AMB-240 ...
  input        RM-STL-PL12, PC-GUS-G14, HW-M12-BOLT ...
  supplier     Alumarel, Bayline, Jorvantek, Kestwood, Quillmont, Ridgeharbour, Valdora
  lot / heat   LOT:26-0611, HEAT:2K4417
  certificate  CERT:APW-CUSMA-2026-01
  passport     DPP:AMB-230  (fields of the internal draft, kind='claim')
"""
import json
import re
from pathlib import Path

import openpyxl

from . import db
from .classify import doc_text
from .config import ROOT
from .ingest import file_path

SUPPLIERS = ["Alumarel", "Bayline", "Jorvantek", "Kestwood", "Quillmont", "Ridgeharbour", "Valdora"]
HS_RE = r"\b(\d{4}\.\d{2})\b"


def norm(s):
    return re.sub(r"\s+", " ", s or "").strip()


def find(con, pattern, doc_type=None, include_inactive=False):
    q = "SELECT id FROM documents WHERE id LIKE ?"
    args = [pattern]
    if doc_type:
        q += " AND doc_type=?"; args.append(doc_type)
    if not include_inactive:
        q += " AND status='relevant'"
    return [r["id"] for r in con.execute(q + " ORDER BY id", args)]


def grab(text, pattern, flags=re.I | re.S):
    m = re.search(pattern, text, flags)
    return (m.group(1).strip() if m.groups() else m.group(0).strip()) if m else None


def line_of(text, needle):
    for ln in text.splitlines():
        if needle.lower() in ln.lower():
            return norm(ln)
    return norm(needle)


def text_of(con, doc_id):
    return "\n".join(t for _, t in doc_text(con, doc_id))


# ------------------------------------------------------------------ BOMs and costing

def extract_boms(con):
    for doc in find(con, "%Engineering_BOMs%.xlsx"):
        wb = openpyxl.load_workbook(file_path(doc), data_only=True)
        for si, ws in enumerate(wb, 1):
            rows = [r for r in ws.iter_rows(values_only=True)]
            if ws.title == "Summary":
                hdr = next(i for i, r in enumerate(rows) if r and r[0] == "Part no.")
                for r in rows[hdr + 1:]:
                    if r and isinstance(r[0], str) and r[0].startswith("AMB-"):
                        pn, name, cust, cpn, dwg, _, mass, _, mat = r[:9]
                        con.execute("""INSERT OR REPLACE INTO products(pn,name,customer,customer_pn,drawing,mass_kg,material_cost)
                                       VALUES (?,?,?,?,?,?,?)""", (pn, name, cust, cpn, dwg, mass, mat))
                        snip = " | ".join(str(x) for x in r[:9])
                        db.add_fact(con, pn, "mass_kg", mass, doc, si, snip, 0.95, extractor="bom")
                        db.add_fact(con, pn, "customer", cust, doc, si, snip, 0.95, extractor="bom")
                        db.add_fact(con, pn, "drawing", dwg, doc, si, snip, 0.95, extractor="bom")
                continue
            pn = ws.title
            hdr = next((i for i, r in enumerate(rows) if r and r[0] == "Line"), None)
            if hdr is None:
                continue
            for r in rows[hdr + 1:]:
                if not r or not isinstance(r[0], (int, float)):
                    note = r[0] if r and isinstance(r[0], str) else None
                    if note and note.startswith("Rev"):
                        db.add_fact(con, pn, "bom_note", note, doc, si, note, 0.95, extractor="bom")
                    continue
                line, ipn, desc, qty, uom, uc, ext, sup, origin, hs = r[:10]
                con.execute("INSERT OR REPLACE INTO bom_lines VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (pn, "engineering", line, ipn, desc, qty, uom, uc, ext, sup, origin, hs, doc, si))
                snip = " | ".join(str(x) for x in r[:10])
                db.add_fact(con, ipn, "description", desc, doc, si, snip, 0.95, extractor="bom")
                db.add_fact(con, ipn, "supplier", sup, doc, si, snip, 0.95, extractor="bom")
                db.add_fact(con, ipn, "hs", hs, doc, si, snip, 0.6, extractor="bom", kind="claim")
                db.add_fact(con, ipn, "origin", origin, doc, si, snip, 0.5, extractor="bom", kind="claim")

    for doc in find(con, "%ERP_BOM_Export%"):
        import csv
        rows = [r for r in csv.DictReader(l for l in open(file_path(doc)) if not l.startswith("#")) if r.get("seq")]
        for r in rows:
            con.execute("INSERT OR REPLACE INTO bom_lines VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (r["parent_item"], "erp", int(r["seq"]), r["component_item"], r["component_desc"],
                         float(r["qty_per"]), r["uom"], float(r["std_cost"]), float(r["ext_std_cost"]),
                         r["vendor_code"], None, None, doc, 1))
        export = grab(open(file_path(doc)).read(), r"# export run ([\d-]+ [\d:]+)")
        if rows:
            db.add_fact(con, rows[0]["parent_item"], "erp_bom_rev", rows[0]["parent_rev"], doc, 1,
                        f"ERP export {export}: parent_rev={rows[0]['parent_rev']}", 0.95, extractor="erp")

    for doc in find(con, "%Costing%.xlsx"):
        wb = openpyxl.load_workbook(file_path(doc), data_only=True)
        rows = list(wb.worksheets[0].iter_rows(values_only=True))
        hdr = next(i for i, r in enumerate(rows) if r and r[0] == "Part no.")
        for r in rows[hdr + 1:]:
            if r and isinstance(r[0], str) and r[0].startswith("AMB-"):
                pn, _, _, cur, native, _, cad, _, conv, unit, _, _, vol = r[:13]
                con.execute("""UPDATE products SET price_cad=?, price_native=?, currency=?, unit_cost=?,
                               conversion_cost=?, annual_volume=? WHERE pn=?""",
                            (cad, native, cur, unit, conv, str(vol), pn))
                snip = " | ".join(str(x) for x in r[:13])
                db.add_fact(con, pn, "price_cad", cad, doc, 1, snip, 0.9, extractor="costing")
                db.add_fact(con, pn, "unit_cost_cad", unit, doc, 1, snip, 0.9, extractor="costing")


# ------------------------------------------------------------------ origin evidence

def _match_input(con, text):
    """Map a goods description to a BOM input part number by token overlap."""
    m = re.search(r"\b((?:RM|PC|HW|CN)-[A-Z0-9-]+)\b", text)
    if m:
        return m.group(1)
    best, score = None, 0
    toks = set(re.findall(r"[a-z0-9]+", text.lower()))
    for r in con.execute("SELECT DISTINCT input_pn, description FROM bom_lines WHERE source='engineering'"):
        dt = set(re.findall(r"[a-z0-9]+", (r["description"] or "").lower()))
        s = len(toks & dt)
        if s > score:
            best, score = r["input_pn"], s
    return best if score >= 3 else None


def extract_supplier_cusma_certs(con):
    for doc in find(con, "03_Purchasing/%CUSMA%"):
        t = text_of(con, doc)
        supplier = next((s for s in SUPPLIERS if s.lower() in doc.lower()), None)
        frm = grab(t, r"Blanket Period From\s+([\d-]+)") or grab(t, r"From (\d{4}-\d\d-\d\d) to")
        to = grab(t, r"Blanket Period To\s+([\d-]+)") or grab(t, r"to (\d{4}-\d\d-\d\d) inclusive")
        signed = grab(t, r"Date Signed\s+([\d-]+)")
        subj = f"CERT:{doc.rsplit('/', 1)[-1].rsplit('.', 1)[0]}"
        db.add_fact(con, subj, "blanket_to", to, doc, 1, line_of(t, "Blanket Period"), 0.95, extractor="cusma_cert")
        db.add_fact(con, subj, "blanket_from", frm, doc, 1, line_of(t, "Blanket Period"), 0.95, extractor="cusma_cert")
        db.add_fact(con, subj, "signed", signed, doc, 1, line_of(t, "Date Signed"), 0.9, extractor="cusma_cert")
        db.add_fact(con, subj, "supplier", supplier, doc, 1, "", 0.95, extractor="cusma_cert")
        goods = t.split("Covered Originating Goods", 1)[-1]
        # rows: description ... HS  criterion  country   (descriptions can wrap)
        chunks = re.split(r"(?=\n\S)", goods)
        buf = ""
        for ch in chunks:
            buf += " " + ch
            m = re.search(HS_RE + r"\s+([A-D])\s+(United States|México|Mexico|Canada)", buf)
            if m:
                desc = norm(buf[:m.start()])
                ipn = _match_input(con, desc)
                if ipn:
                    snip = norm(buf)[:200]
                    db.add_fact(con, ipn, "origin", m.group(3), doc, 1, snip, 0.95, extractor="cusma_cert")
                    db.add_fact(con, ipn, "cusma_cert", subj, doc, 1, snip, 0.95, extractor="cusma_cert")
                    db.add_fact(con, ipn, "cusma_cert_valid_to", to, doc, 1, snip, 0.95, extractor="cusma_cert")
                    db.add_fact(con, ipn, "hs_supplier", m.group(1), doc, 1, snip, 0.9, extractor="cusma_cert")
                buf = buf[m.end():]


def extract_avonbrook_certificate(con):
    for doc in find(con, "05_Trade/CUSMA/APW-CUSMA%"):
        t = text_of(con, doc)
        subj = "CERT:APW-CUSMA-2026-01"
        db.add_fact(con, subj, "certifier", grab(t, r"1\. Certifier\s+(.+?)\n\s*2\.") and
                    norm(grab(t, r"1\. Certifier\s+(.+?)Avonbrook")), doc, 1, line_of(t, "Certifier"), 0.9,
                    extractor="apw_cert")
        frm, to = re.search(r"From (\d{4}-\d\d-\d\d) to (\d{4}-\d\d-\d\d)", t).groups()
        db.add_fact(con, subj, "blanket_from", frm, doc, 1, line_of(t, "Blanket period"), 0.95, extractor="apw_cert")
        db.add_fact(con, subj, "blanket_to", to, doc, 1, line_of(t, "Blanket period"), 0.95, extractor="apw_cert")
        db.add_fact(con, subj, "importer", "Brennick Material Handling Inc.", doc, 1, line_of(t, "Importer"), 0.95,
                    extractor="apw_cert")
        for pn in re.findall(r"\n\s*(AMB-\d{3})\b", t):
            seg = t.split(pn, 1)[1][:400]
            seg = seg.split("\nAMB-", 1)[0]
            hs = grab(seg, HS_RE)
            db.add_fact(con, subj, "covers", pn, doc, 1, norm(pn + seg)[:200], 0.95, extractor="apw_cert")
            db.add_fact(con, pn, "hs_on_certificate", hs or "(blank)", doc, 1, norm(pn + seg)[:200], 0.95,
                        extractor="apw_cert", kind="claim")


def extract_supplier_declarations(con):
    for doc in find(con, "%", doc_type="supplier_declaration"):
        t = text_of(con, doc)
        supplier = next((s for s in SUPPLIERS if s.lower() in doc.lower()), None)
        if "does not certify" in t:
            db.add_fact(con, supplier, "certifies_origin", "no (distributor)", doc, 1,
                        line_of(t, "does not certify"), 0.95, extractor="declaration")
        for ipn in re.findall(r"\b(PC-[A-Z0-9-]+)\b", t):
            seg = t.split(ipn, 1)[1][:300]
            val = "unknown" if re.search(r"unknown|various", seg, re.I) else norm(seg.split("\n")[0])
            db.add_fact(con, ipn, "origin", val, doc, 1, norm(ipn + seg)[:220], 0.9, extractor="declaration")


def extract_mill_certs(con):
    docs = [r["doc_id"] for r in con.execute(
        "SELECT DISTINCT doc_id FROM pages WHERE doc_id LIKE '03_Purchasing/%' AND "
        "(upper(text) LIKE '%MILL TEST REPORT%' OR upper(text) LIKE '%CERTIFICAT D''USINE%' OR text LIKE '%Heat Number%')")]
    for doc in docs:
        t = text_of(con, doc)
        flat = norm(t)
        if "Alumarel" in t:
            lot = grab(t, r"Numéro de lot\s+([\d-]+)")
            subj = f"LOT:{lot}"
            cast = grab(flat, r"Pays de coulée\s+(Canada \(Québec\)|[A-Z][\w ]+?)\s+Client") or \
                grab(flat, r"Billette Coulée aux? ([\wÉé ]+?) \(")
            rec = grab(flat, r"Contenu recyclé\s+(\d+)\s*%")
            for ipn in set(re.findall(r"(RM-AL-[A-Z0-9]+)", t)):
                db.add_fact(con, subj, "input", ipn, doc, 1, line_of(t, ipn), 0.95, extractor="mill_cert")
            db.add_fact(con, subj, "cast_country", cast, doc, 1,
                        line_of(t, "Billette") if "Billette" in t else line_of(t, "Pays de coulée"), 0.95,
                        extractor="mill_cert")
            db.add_fact(con, subj, "recycled_pct", rec, doc, 1, line_of(t, "Contenu recyclé"), 0.95,
                        extractor="mill_cert", unit="%")
            db.add_fact(con, subj, "invoice", grab(t, r"Facture associée\s+(FA-[\d-]+)"), doc, 1,
                        line_of(t, "Facture associée"), 0.9, extractor="mill_cert")
            if "exceptionnel" in t:
                db.add_fact(con, subj, "note", "Imported billet (temporary shortage)", doc, 1,
                            line_of(t, "Remarque"), 0.9, extractor="mill_cert")
        else:  # steel mill test reports (native or OCR)
            heat = grab(flat, r"Heat Number\s+((?=[A-Z0-9]*\d)[A-Z0-9]{5,7})\b") or grab(flat, r"\b(\d[A-Z]\d{4}|B\d{5}|4\d{5})\b")
            origin = grab(flat, r"(?:Melted and (?:poured|manufactured) in|Melted and\s+manufactured in)\s+([A-Z][A-Za-z ]+?)(?:,| \d|$| Heat| CHEM)")
            if not origin and "Korea" in flat:
                origin = "Republic of Korea"
            origin = re.sub(r"^(?:[a-z]+ )+", "", origin or "")  # drop OCR noise such as a stray "mm"
            material = grab(flat, r"Material\s+(ASTM [^|]+?|CSA [^|]+?)(?: Origin| Heat| \d{4}-|$)") or ""
            subj = f"HEAT:{heat}"
            db.add_fact(con, subj, "melt_country", origin, doc, 1, line_of(t, "Melted") or flat[:160],
                        0.85 if "ocr" in doc else 0.9, extractor="mill_cert")
            db.add_fact(con, subj, "material", norm(material), doc, 1, line_of(t, "Material"), 0.8, extractor="mill_cert")
    # heat -> input via invoices that quote the heat number
    for r in con.execute("SELECT subject FROM facts WHERE subject LIKE 'HEAT:%' GROUP BY subject").fetchall():
        heat = r["subject"][5:]
        for p in con.execute("SELECT doc_id, page, text FROM pages WHERE text LIKE ? AND doc_id LIKE '%INV%'",
                             (f"%{heat}%",)):
            before = re.findall(r"\b(RM-[A-Z0-9]+-[A-Z0-9]+)\b", p["text"].split(heat)[0])
            ipn = before[-1] if before else None
            if ipn:
                db.add_fact(con, r["subject"], "input", ipn, p["doc_id"], p["page"], line_of(p["text"], heat),
                            0.85, extractor="invoice")


def extract_lot_environment(con):
    """Per-lot environmental values from the current Alumarel spec sheet (French)."""
    for doc in find(con, "%Fiche_technique%", doc_type="spec_sheet"):
        t = text_of(con, doc)
        for lot, rec, co2 in re.findall(r"(\d\d-\d{4})\s+(\d+)\s*%\s+([\d,]+)\s*kg CO2e/kg", t):
            db.add_fact(con, f"LOT:{lot}", "recycled_pct", rec, doc, 1, f"{lot} {rec} % {co2} kg CO2e/kg", 0.95,
                        extractor="fiche", unit="%")
            db.add_fact(con, f"LOT:{lot}", "carbon_kgco2e_per_kg", co2.replace(",", "."), doc, 1,
                        f"{lot} {rec} % {co2} kg CO2e/kg", 0.95, extractor="fiche")
        if "ne s'appliquent pas" in t:
            db.add_fact(con, "Alumarel", "typical_values_rule",
                        "Typical values do not apply to imported-billet lots; declare per lot", doc, 1,
                        line_of(t, "ne s'appliquent pas"), 0.95, extractor="fiche")
    for doc in find(con, "%Fiche_technique%", include_inactive=True):
        t = text_of(con, doc)
        rev = grab(t, r"Révision\s+([\d-]+)")
        typ = grab(norm(t), r"Empreinte carbone typique\s*:\s*([\d,]+)")
        if typ:
            db.add_fact(con, "Alumarel", "typical_carbon_kgco2e_per_kg", typ.replace(",", "."), doc, 1,
                        f"Révision {rev}: " + line_of(t, "Empreinte carbone typique"), 0.8, extractor="fiche",
                        kind="claim")


def extract_receiving(con):
    for doc in find(con, "%receiving_log_2026%"):
        wb = openpyxl.load_workbook(file_path(doc), data_only=True)
        for r in wb.worksheets[0].iter_rows(values_only=True):
            if not r or not str(r[0] or "").startswith("RCV-"):
                continue
            rcv, date, sup, po, inv, ipn, desc, qty, uom, lot, origin_note, insp, by, ncr, note = (list(r) + [None] * 15)[:15]
            d = str(date)[:10]
            snip = " | ".join("" if x is None else str(x)[:40] for x in r[:15])
            db.add_fact(con, ipn, "received", f"{d} · {sup} · {qty} {uom} · {inv}" + (f" · lot {lot}" if lot else ""),
                        doc, 1, snip, 0.95, extractor="receiving")
            if lot:
                prefix = "HEAT" if sup == "Ridgeharbour" else "LOT"
                db.add_fact(con, f"{prefix}:{lot}", "input", ipn, doc, 1, snip, 0.95, extractor="receiving")
                db.add_fact(con, f"{prefix}:{lot}", "received", d, doc, 1, snip, 0.95, extractor="receiving")
            if origin_note:
                db.add_fact(con, ipn, "origin", origin_note, doc, 1, snip, 0.4, extractor="receiving", kind="claim")
            if note:
                db.add_fact(con, ipn, "receiving_note", note, doc, 1, snip, 0.9, extractor="receiving")
            if ipn and not ipn.startswith(("RM-", "PC-", "HW-", "CN-")):
                db.add_fact(con, ipn, "description", desc, doc, 1, snip, 0.9, extractor="receiving")
                db.add_fact(con, ipn, "supplier", sup, doc, 1, snip, 0.9, extractor="receiving")


def extract_invoices(con):
    for doc in find(con, "03_Purchasing/%", doc_type="invoice"):
        t = text_of(con, doc)
        supplier = next((s for s in SUPPLIERS if s.lower() in doc.lower()), None)
        coo = grab(t, r"Country of Origin\s*[:\n ]\s*(Taiwan|USA|United States|Mexico|México|Canada)") or \
            grab(t, r"País de origen\s*/?\s*(México)")
        items = set(re.findall(r"\b((?:RM|PC|HW|CN)-[A-Z0-9]+(?:-[A-Z0-9]+)*)\b", t))
        for ipn in items:
            if coo:
                db.add_fact(con, ipn, "origin", coo, doc, 1, line_of(t, "Country of Origin") if "Country" in t
                            else line_of(t, "País"), 0.85, extractor="invoice")
        if "TVQ" in t and re.search(r"TVQ \(9,975", t):
            db.add_fact(con, doc.rsplit("/", 1)[-1], "tax_charged", "TPS + TVQ (Québec)", doc, 1,
                        line_of(t, "TVQ ("), 0.9, extractor="invoice")


# ------------------------------------------------------------------ suppliers and certificates

def extract_supplier_quality(con):
    for doc in find(con, "%", doc_type="iso_certificate") + find(con, "%Certificat_ISO9001%"):
        t = norm(text_of(con, doc))
        supplier = next((s for s in SUPPLIERS if s.lower() in t.lower()), None)
        to = grab(t, r"(?:Valid To|Válido hasta / (?:\S+ )?|Date d'expiration|Expiration Date:?)\s*(\d{4}-\d\d-\d\d)") \
            or grab(t, r"échu depuis le \d+ \w+ \d{4} \((\d{4}-\d\d-\d\d)\)")
        if supplier and to:
            db.add_fact(con, supplier, "iso9001_valid_to", to, doc, 1, t[t.find(to) - 120:t.find(to) + 20], 0.9,
                        extractor="iso")
        if "échu" in t:
            db.add_fact(con, supplier, "iso9001_status", "expired 2026-06-30; renewal audit postponed to Jan 2027",
                        doc, 1, grab(t, r"(Par conséquent.{0,120})"), 0.95, extractor="iso")
    for doc in find(con, "%Approved_Supplier_List%"):
        wb = openpyxl.load_workbook(file_path(doc), data_only=True)
        approved = []
        for r in wb.worksheets[0].iter_rows(values_only=True):
            if r and r[1] and r[0] and len(str(r[0])) == 3 and r[0] != "Code":
                name = next((s for s in SUPPLIERS if s.lower() in str(r[1]).lower()), r[1])
                approved.append(name)
                snip = " | ".join("" if x is None else str(x)[:30] for x in r[:12])
                db.add_fact(con, name, "asl_status", r[11], doc, 1, snip, 0.95, extractor="asl")
                db.add_fact(con, name, "asl_iso_claim", r[6], doc, 1, snip, 0.9, extractor="asl", kind="claim")
        db.add_fact(con, "ASL", "approved_suppliers", ", ".join(approved), doc, 1, "Approved Supplier List rev 2025-11",
                    0.95, extractor="asl")
    for doc in find(con, "%WCA_W47%"):
        t = norm(text_of(con, doc))
        db.add_fact(con, "Avonbrook", "csa_w47_1_scope", grab(t, r"(This certification applies to steel only \(no aluminium\))") or
                    grab(t, r"Scope (.{0,60})"), doc, 1, grab(t, r"(Standard CSA W47.1.{0,160})"), 0.9, extractor="cert")
        db.add_fact(con, "Avonbrook", "csa_w47_1_valid_to", grab(t, r"Valid To (\d{4}-\d\d-\d\d)"), doc, 1,
                    grab(t, r"(Valid To \d{4}-\d\d-\d\d)"), 0.9, extractor="cert")


# ------------------------------------------------------------------ claims to test

def extract_claims(con):
    """Marketing copy, internal trackers and emails: things people *said*, to check against evidence."""
    for doc in find(con, "%Product_Overview%") + find(con, "website/%"):
        t = text_of(con, doc)
        if re.search(r"100% North American", t, re.I):
            db.add_fact(con, "AMB Series", "supply_chain_claim", "100% North American supply chain", doc, 1,
                        line_of(t, "North American"), 0.9, extractor="claims", kind="claim")
        if re.search(r"Québec aluminium", t, re.I):
            db.add_fact(con, "AMB Series", "aluminium_claim", "Low-carbon Québec aluminium", doc, 1,
                        line_of(t, "Québec aluminium"), 0.9, extractor="claims", kind="claim")
    for doc in find(con, "%Origin_Tracker%.xlsx"):
        wb = openpyxl.load_workbook(file_path(doc), data_only=True)
        for r in wb.worksheets[0].iter_rows(values_only=True):
            if r and isinstance(r[0], str) and re.match(r"(RM|PC|HW|CN)-", r[0]):
                snip = " | ".join("" if x is None else str(x)[:30] for x in r[:11])
                db.add_fact(con, r[0], "origin", r[7], doc, 1, snip, 0.5, extractor="tracker", kind="claim")
    for doc in find(con, "%Section232%.xlsx"):
        wb = openpyxl.load_workbook(file_path(doc), data_only=True)
        ws = wb["Component detail"]
        for r in ws.iter_rows(values_only=True):
            if r and r[0] in ("AMB-220", "AMB-240") and r[1]:
                snip = " | ".join("" if x is None else str(x) for x in r[:9])
                if r[6]:
                    db.add_fact(con, r[1], "origin", r[6], doc, 3, snip, 0.5, extractor="s232", kind="claim")
                db.add_fact(con, r[1], "s232_material", r[2], doc, 3, snip, 0.6, extractor="s232", kind="claim")
                if "rubber" in str(r[2]).lower() and "steel balance" in str(r[5]):
                    db.add_fact(con, r[1], "s232_counted_as", "steel", doc, 3, snip, 0.9, extractor="s232", kind="claim")
    # emails and notes
    for p in con.execute("SELECT doc_id, page, text FROM pages WHERE doc_id IN "
                         "(SELECT id FROM documents WHERE status='relevant')"):
        t = p["text"]
        if "we put 7326.90 on invoices" in t or "Which is right??" in t:
            db.add_fact(con, "AMB-240", "hs_internal_note", "7326.90 vs 8431.39 unresolved", p["doc_id"], p["page"],
                        line_of(t, "Which is right"), 0.9, extractor="notes", kind="claim")
        if re.search(r"HTS classification \(we use 8431\.39\)", t):
            db.add_fact(con, "Brennick", "hs_customer", "8431.39", p["doc_id"], p["page"], line_of(t, "8431.39"),
                        0.9, extractor="email", kind="claim")
        if "exempt from the new 50% tariffs" in t:
            db.add_fact(con, "Avonbrook", "tariff_belief", "CUSMA certificate makes us exempt from the 50% tariffs",
                        p["doc_id"], p["page"], line_of(t, "exempt from"), 0.9, extractor="email", kind="claim")
        if "it's just a form" in t:
            db.add_fact(con, "CERT:APW-CUSMA-2026-01", "prepared_as", "\"just a form\" (no evidence file)",
                        p["doc_id"], p["page"], line_of(t, "just a form"), 0.9, extractor="email", kind="claim")
        if "billette importée" in t:
            db.add_fact(con, "LOT:26-0611", "note", "Supplier email: imported billet used for PO-26-0117",
                        p["doc_id"], p["page"], line_of(t, "billette importée"), 0.9, extractor="email")
        if "ERP BOM updated" in t and "pending" in t:
            db.add_fact(con, "AMB-220", "ecn_erp_status", "ECN-26-003: ERP BOM update pending", p["doc_id"], p["page"],
                        line_of(t, "ERP BOM updated"), 0.95, extractor="ecn")
        if "values for the actual aluminium lots" in t:
            db.add_fact(con, "DPP:AMB-230", "customer_requirement", "Lot-level recycled content with supplier source",
                        p["doc_id"], p["page"], line_of(t, "actual aluminium lots"), 0.95, extractor="email")
    for p in con.execute("SELECT doc_id, page, text FROM pages WHERE doc_id LIKE '04_Engineering/%'"):
        m = re.search(r"MASS:\s*([\d.]+)\s*kg", p["text"]) or re.search(r"Mass:\s*([\d.]+)\s*kg", p["text"])
        pn = grab(p["doc_id"], r"(AMB-\d{3})")
        if m and pn:
            db.add_fact(con, pn, "mass_kg", m.group(1), p["doc_id"], p["page"], line_of(p["text"], m.group(0)),
                        0.95, extractor="drawing")
    for p in con.execute("SELECT doc_id, page, text FROM pages WHERE doc_id LIKE '02_Sales/Brennick/4500012877%'"):
        for pn in ("AMB-240", "AMB-220"):
            hs = grab(p["text"].split(pn, 1)[-1][:200], HS_RE)
            if hs:
                db.add_fact(con, pn, "hs_customer_po", hs, p["doc_id"], p["page"], line_of(p["text"], pn), 0.9,
                            extractor="po", kind="claim")


def extract_dpp_draft(con):
    for doc in find(con, "%DPP_Data_Draft%"):
        wb = openpyxl.load_workbook(file_path(doc), data_only=True)
        for r in wb.worksheets[0].iter_rows(values_only=True):
            if r and isinstance(r[0], int):
                _, field, value, unit, source, status, comment = (list(r) + [None] * 7)[:7]
                snip = f"#{r[0]} {field}: {value} {unit or ''} (source: {source or '-'}; {status}; {comment or ''})"
                db.add_fact(con, "DPP:AMB-230", field, value, doc, 1, snip, 0.7, extractor="dpp_draft", kind="claim")


def extract_vision(con):
    path = ROOT / "annotations" / "vision_observations.json"
    if not path.exists():
        return
    for o in json.loads(path.read_text())["observations"]:
        if con.execute("SELECT 1 FROM documents WHERE id=?", (o["doc_id"],)).fetchone():
            db.add_fact(con, o["subject"], o["attribute"], o["value"], o["doc_id"], 1, o["snippet"],
                        o["confidence"], method="vision", extractor="vision",
                        kind="claim" if "claim" in o["attribute"] else "evidence")


def extract_all(con, verbose=True):
    con.execute("DELETE FROM facts")
    con.execute("DELETE FROM bom_lines")
    con.execute("DELETE FROM products")
    for fn in (extract_boms, extract_supplier_cusma_certs, extract_avonbrook_certificate,
               extract_supplier_declarations, extract_mill_certs, extract_lot_environment, extract_receiving,
               extract_invoices, extract_supplier_quality, extract_claims, extract_dpp_draft, extract_vision):
        fn(con)
    if verbose:
        n = con.execute("SELECT COUNT(*) FROM facts").fetchone()[0]
        print(f"extract: {n} facts, {con.execute('SELECT COUNT(*) FROM bom_lines').fetchone()[0]} BOM lines")
