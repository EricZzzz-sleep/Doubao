"""Step 2: what IS each file? Type, language, and whether it should be used at all.

Classifies by content first (filenames lie), using transparent keyword rules. If an LLM key is
configured, unresolved files can be sent to the model (see llm.py); the rules alone cover the demo.
"""
import re
from collections import defaultdict

from . import config

# (doc_type, patterns matched against lowercased text; first match wins)
TYPE_RULES = [
    ("edi", [r"^isa\*", r"\nst\*8\d\d\*"]),
    ("origin_certification", [r"certification of origin", r"certificación de origen"]),
    ("supplier_declaration", [r"supplier declaration", r"does not certify the origin"]),
    ("mill_certificate", [r"mill test report", r"certificat d'usine", r"certificate of inspection.*heat"]),
    ("iso_certificate", [r"certificate of registration", r"renouvellement iso", r"report de l'audit"]),
    ("certificate_of_conformance", [r"certificate of conformance", r"certificate of company certification"]),
    ("engineering_change", [r"engineering change notice"]),
    ("bom", [r"engineering bom", r"bill of materials", r"parent_item,parent_desc"]),
    ("costing", [r"standard costing"]),
    ("origin_tracker", [r"cusma origin tracker"]),
    ("metal_content_declaration", [r"section 232 metal content"]),
    ("dpp_draft", [r"digital product passport data", r"fiche technique.*english summary"]),
    ("spec_sheet", [r"fiche technique", r"product spec", r"product overview", r"amb series: engineered"]),
    ("drawing", [r"dwg no:"]),
    ("invoice", [r"\binvoice\b", r"\bfacture\b", r"\bfactura\b"]),
    ("purchase_order", [r"purchase order"]),
    ("packing_slip", [r"packing (slip|list)", r"bon de livraison"]),
    ("supplier_list", [r"approved supplier list", r"vendor_id,vendor_code"]),
    ("broker_document", [r"customs broker", r"duty summary"]),
    ("email", [r"^from: .*\n"]),
    ("quality_document", [r"quality manual", r"\bqp-\d\d\b", r"ncr-", r"corrective action", r"calibration"]),
    ("website", [r"avonbrook precision works.*(capabilities|industries)"]),
]

JUNK = [r"fantasy hockey", r"lunch order", r"holiday party", r"parking lot", r"promo", r"new text document",
        r"bowling", r"potluck", r"birthday", r"team night", r"pizza", r"hockey pool", r"office party"]
SENSITIVE = [r"do not share", r"\bsin\b", r"home address", r"emergency contact"]

FR = r"\b(le|la|les|des|du|une|est|pour|avec|nous|votre|facture|cornière|lot|numéro)\b"
ES = r"\b(el|los|las|del|una|para|con|nuestro|factura|país|cantidad)\b"
EN = r"\b(the|and|for|with|this|your|our|invoice|quantity|please)\b"


def language(text: str) -> str:
    t = text.lower()
    scores = {k: len(re.findall(p, t)) for k, p in (("fr", FR), ("es", ES), ("en", EN))}
    lang = max(scores, key=scores.get)
    if scores[lang] == 0:
        return "unknown"
    # Bilingual docs (e.g. Spanish/English invoices) keep both tags
    second = sorted(scores, key=scores.get)[-2]
    if scores[second] > 0.5 * scores[lang] and scores[second] > 8:
        return f"{lang}+{second}"
    return lang


def doc_type(doc_id: str, text: str) -> str:
    t = text.lower()[:6000]
    name = doc_id.lower()
    if doc_id.startswith("website/"):
        return "website"
    for typ, pats in TYPE_RULES:
        if any(re.search(p, t, re.M) for p in pats):
            return typ
    if name.endswith((".jpg", ".png")):
        return "photo"
    if name.endswith(".xlsx"):
        return "spreadsheet"
    return "other"


def first_date(text: str) -> str | None:
    m = re.search(r"\b(20\d\d)-(\d\d)-(\d\d)\b", text)
    if m:
        return m.group(0)
    m = re.search(r"Date: \w{3}, (\d{1,2}) (\w{3}) (20\d\d)", text)
    if m:
        months = "jan feb mar apr may jun jul aug sep oct nov dec".split()
        mo = months.index(m.group(2).lower()) + 1
        return f"{m.group(3)}-{mo:02d}-{int(m.group(1)):02d}"
    return None


REV_PATTERNS = [
    re.compile(r"(?P<stem>.+?)_Rev(?P<rev>[A-Z])\b", re.I),
    re.compile(r"(?P<stem>.+?)_rev(?P<rev>\d{4}(?:-\d\d)?)", re.I),
    re.compile(r"(?P<stem>QM-001).*?v(?P<rev>\d-\d)", re.I),
]


def classify(con, verbose=True):
    docs = con.execute("SELECT id, sha256 FROM documents ORDER BY id").fetchall()
    by_hash = defaultdict(list)
    for d in docs:
        text = "\n".join(r["text"] for r in con.execute(
            "SELECT text FROM pages WHERE doc_id=? ORDER BY page", (d["id"],)))
        t = text.lower()
        typ = doc_type(d["id"], text)
        status, reason = "relevant", ""
        name = d["id"].lower()
        excl = [p for p in config.SETTINGS.get("exclude_patterns", [])]
        if any(re.search(p, t[:4000]) for p in excl):
            status, reason = "excluded", "Matches exclude_patterns in tradeready.json (not company data)"
        elif any(re.search(p, t + " " + name) for p in SENSITIVE) or "do_not_share" in name:
            status, reason = "sensitive", "Personal/HR data: excluded from AI processing"
        elif any(re.search(p, t[:3000] + " " + name.replace("_", " ")) for p in JUNK):
            status, reason = "junk", "Not product or compliance related"
        elif "/copy_of" in name or name.startswith("copy_of") or " (2)" in name:
            status, reason = "duplicate", "Copy of another file"
        if not text.strip():
            reason = (reason + "; " if reason else "") + "no readable text"
        con.execute("UPDATE documents SET doc_type=?, language=?, status=?, status_reason=?, doc_date=? WHERE id=?",
                    (typ, language(text), status, reason, first_date(text), d["id"]))
        by_hash[d["sha256"]].append(d["id"])

    # Exact duplicates: keep the shortest path as the winner
    for ids in by_hash.values():
        if len(ids) > 1:
            keep = sorted(ids, key=len)[0]
            for other in ids:
                if other != keep:
                    con.execute("UPDATE documents SET status='duplicate', duplicate_of=?, "
                                "status_reason='Identical bytes' WHERE id=?", (keep, other))

    # Revisions: older revision of the same document is superseded (history kept)
    groups = defaultdict(list)
    for d in docs:
        base = d["id"].rsplit("/", 1)[-1].rsplit(".", 1)[0]
        for pat in REV_PATTERNS:
            m = pat.match(base)
            if m:
                folder = d["id"].rsplit("/", 1)[0]
                groups[(folder, m.group("stem").lower())].append((m.group("rev").upper(), d["id"]))
                break
    for (_, _stem), revs in groups.items():
        if len(revs) > 1:
            revs.sort()
            latest = revs[-1][1]
            for _, did in revs[:-1]:
                con.execute("UPDATE documents SET status='superseded', duplicate_of=?, "
                            "status_reason='Older revision; newer exists' WHERE id=? AND status='relevant'",
                            (latest, did))
    if verbose:
        rows = con.execute("SELECT status, COUNT(*) n FROM documents GROUP BY status").fetchall()
        print("classify:", ", ".join(f"{r['status']}={r['n']}" for r in rows))


def doc_text(con, doc_id: str) -> list[tuple[int, str]]:
    return [(r["page"], r["text"]) for r in con.execute(
        "SELECT page, text FROM pages WHERE doc_id=? ORDER BY page", (doc_id,))]
