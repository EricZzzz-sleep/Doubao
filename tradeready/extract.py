"""Turn any manufacturer's folder into typed facts with provenance. No company-specific code.

How it decides what a value means:
  * Spreadsheets/CSVs: header row -> canonical columns -> table kind (BOM, receiving log, supplier list, ...).
  * Documents: who wrote it (self / supplier / customer / third party) + what it is (origin certification,
    supplier declaration, mill certificate, quality certificate, invoice, marketing, email) + multilingual labels.
  * Evidence vs claim: statements about origin made by a third party in a formal document are evidence;
    anything the company says about itself (spreadsheets, emails, website, drafts) is a claim to be tested.

Subjects: product codes, input (item) codes, party names, LOT:<lot/heat>, CERT:<file>, DRAFT:<product>, SELF.
"""
import json
import re
from collections import defaultdict

from . import config, db
from .lexicon import (CLAIM_PATTERNS, CURRENCY, DOC_SIGNALS, LABELS, REGIONS, RISK_PHRASES, STANDARDS,
                      country_code, fold, is_unknown_origin)
from .profile import Profile, add_party
from .tables import looks_like_code, num, read_tables

HS_RE = re.compile(r"(?<![\d.])(\d{4}\.\d{2})(?:\.\d{2,4})?(?![\d])")
DATE_RE = re.compile(r"\b(20\d\d-\d\d-\d\d)\b")
SELF = "SELF"


def norm(s):
    return re.sub(r"\s+", " ", str(s or "")).strip()


def relevant_docs(con, exts=None):
    q = "SELECT * FROM documents WHERE status='relevant'"
    rows = [dict(r) for r in con.execute(q)]
    return [r for r in rows if not exts or r["ext"] in exts]


def doc_pages(con, doc_id):
    return [(r["page"], r["text"]) for r in con.execute(
        "SELECT page, text FROM pages WHERE doc_id=? ORDER BY page", (doc_id,))]


def code_regex(codes):
    codes = sorted({c for c in codes if c}, key=len, reverse=True)
    if not codes:
        return None
    return re.compile(r"(?<![A-Za-z0-9-])(" + "|".join(re.escape(c) for c in codes) + r")(?![A-Za-z0-9])")


def labeled(text, key, span=90):
    """Yield (following_text, original_line) for every multilingual label of type `key`."""
    lines = text.splitlines()
    folded = [fold(l) for l in lines]
    for i, fl in enumerate(folded):
        for lab in LABELS[key]:
            for m in re.finditer(r"(?<![a-z])" + lab + r"(?![a-z])", fl):
                after = fl[m.end():] + " " + " ".join(folded[i + 1:i + 3])
                yield after[:span], norm(lines[i])


# ====================================================================== tables

class Ctx:
    """Shared state while extracting one folder."""

    def __init__(self, con):
        self.con = con
        self.prof = Profile(con)
        cc = self.prof.self_country or "CA"
        self.home_ccy = config.SETTINGS.get("currency") or CURRENCY.get(cc, "CAD")
        self.products, self.items, self.lots = set(), set(), set()
        self.item_desc = {}
        self.item_supplier = {}

    def party(self, value, role="supplier"):
        if not value:
            return None
        v = str(value).strip()
        p = self.prof.match(v)
        if p:
            return p
        add_party(self.con, v, role, None, (), "table")
        self.prof = Profile(self.con)
        return v


def parties_from_tables(con):
    """Vendor/customer masters and supplier lists -> parties. Runs before authorship is assigned."""
    for d in relevant_docs(con, {".xlsx", ".csv"}):
        for t in read_tables(d["id"]):
            hdr = fold(" ".join(t.headers) + " " + d["id"])
            if t.kind == "party_master":
                role = "supplier" if re.search(r"vendor|supplier|fournisseur|proveedor", hdr) else \
                    "customer" if re.search(r"cust|client", hdr) else "unknown"
                for r in t.rows:
                    name = t.get(r, "supplier") or t.get(r, "customer") or t.get(r, "description")
                    if not name or not isinstance(name, str):
                        continue
                    email = t.get(r, "email") or ""
                    dom = email.split("@")[-1].lower() if "@" in str(email) else None
                    add_party(con, name, role, country_code(t.get(r, "country")), [dom] if dom else [], d["id"])
            elif t.kind == "supplier_list":
                for r in t.rows:
                    name = t.get(r, "supplier")
                    if name and isinstance(name, str) and len(name) > 3:
                        add_party(con, name, "supplier", None, (), d["id"])


def extract_tables(ctx):
    con = ctx.con
    tables = [t for d in relevant_docs(con, {".xlsx", ".csv"}) for t in read_tables(d["id"]) if t.kind]
    by_kind = defaultdict(list)
    for t in tables:
        by_kind[t.kind].append(t)

    # products first (so BOM sheets named after a product are recognised)
    for t in by_kind["product_master"] + by_kind["costing"]:
        for r in t.rows:
            pn = t.get(r, "product")
            if looks_like_code(pn):
                ctx.products.add(str(pn))
    for t in by_kind["bom"]:
        for r in t.rows:
            pn = t.get(r, "parent") or t.get(r, "product")
            if looks_like_code(pn):
                ctx.products.add(str(pn))

    for t in by_kind["product_master"] + by_kind["costing"]:
        for r in t.rows:
            pn = t.get(r, "product")
            if not looks_like_code(pn):
                continue
            snip = t.snippet(r)
            cust = ctx.party(t.get(r, "customer"), "customer") if t.get(r, "customer") else None
            con.execute("INSERT OR IGNORE INTO products(pn, doc_id) VALUES (?,?)", (pn, t.doc_id))
            sets = {"name": t.get(r, "description"), "customer": cust, "customer_pn": t.get(r, "customer_pn"),
                    "drawing": t.get(r, "drawing"), "mass_kg": num(t.get(r, "mass"))}
            for k, v in sets.items():
                if v not in (None, ""):
                    con.execute(f"UPDATE products SET {k}=COALESCE({k}, ?) WHERE pn=?", (v, pn))
                    db.add_fact(con, pn, k, v, t.doc_id, t.sheet, snip, 0.9, extractor="table:product")
            if t.get(r, "origin"):
                db.add_fact(con, pn, "declared_origin_content", t.get(r, "origin"), t.doc_id, t.sheet, snip, 0.6,
                            extractor="table:product", kind="claim")
            if t.get(r, "hs"):
                db.add_fact(con, pn, "hs_stated", t.get(r, "hs"), t.doc_id, t.sheet, snip, 0.6,
                            extractor="table:product", kind="claim")

    for t in by_kind["costing"]:
        price_cols = [(i, fold(h)) for i, h in enumerate(t.headers) if "price" in fold(h) or "prix" in fold(h)
                      or "precio" in fold(h)]
        home = [(i, h) for i, h in price_cols if fold(ctx.home_ccy) in h]
        cand = home or price_cols
        cand.sort(key=lambda x: (max([int(y) for y in re.findall(r"20\d\d", x[1])] or [0]), "native" not in x[1]))
        pcol = cand[-1][0] if cand else t.cols.get("price")
        for r in t.rows:
            pn = t.get(r, "product")
            if not looks_like_code(pn):
                continue
            price = num(r[pcol]) if pcol is not None and pcol < len(r) else None
            cost = num(t.get(r, "unit_total_cost"))
            con.execute("INSERT OR IGNORE INTO products(pn, doc_id) VALUES (?,?)", (pn, t.doc_id))
            if t.get(r, "description"):
                con.execute("UPDATE products SET name=COALESCE(name, ?) WHERE pn=?", (t.get(r, "description"), pn))
            if t.get(r, "customer"):
                con.execute("UPDATE products SET customer=COALESCE(customer, ?) WHERE pn=?",
                            (ctx.party(t.get(r, "customer"), "customer"), pn))
            if price:
                con.execute("UPDATE products SET price_cad=COALESCE(price_cad, ?) WHERE pn=?", (price, pn))
                db.add_fact(con, pn, "price_home", price, t.doc_id, t.sheet, t.snippet(r), 0.85,
                            extractor="table:costing", unit=ctx.home_ccy)
            if cost:
                con.execute("UPDATE products SET unit_cost=COALESCE(unit_cost, ?) WHERE pn=?", (cost, pn))
                db.add_fact(con, pn, "unit_cost_home", cost, t.doc_id, t.sheet, t.snippet(r), 0.85,
                            extractor="table:costing", unit=ctx.home_ccy)

    # BOMs: product from parent/product column, else sheet name, else title
    for t in by_kind["bom"]:
        ctx_pn = None
        for cand in (t.sheet_name, t.title):
            m = code_regex(ctx.products).search(str(cand)) if ctx.products else None
            if m:
                ctx_pn = m.group(1)
                break
        source = f"{t.doc_id}#{t.sheet_name}"
        n = 0
        for r in t.rows:
            pn = t.get(r, "parent") or t.get(r, "product") or ctx_pn
            item = t.get(r, "item")
            if not pn or not looks_like_code(item) or str(item) == str(pn):
                if pn and isinstance(r[0], str) and re.match(r"rev\b", fold(r[0])):
                    db.add_fact(con, pn, "bom_note", r[0], t.doc_id, t.sheet, r[0], 0.9, extractor="table:bom")
                continue
            n += 1
            pn, item = str(pn), str(item)
            ctx.products.add(pn)
            ctx.items.add(item)
            sup = t.get(r, "supplier")
            sup = ctx.party(sup) if sup and not looks_like_code(sup) else (sup or None)
            desc = t.get(r, "description")
            unit = num(t.get(r, "unit_cost") or t.get(r, "unit_total_cost"))
            ext = num(t.get(r, "ext_cost"))
            qty = num(t.get(r, "qty"))
            if ext is None and unit is not None and qty is not None:
                ext = round(unit * qty, 2)
            line = int(num(t.get(r, "line")) or n)
            con.execute("INSERT OR REPLACE INTO bom_lines VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (pn, source, line, item, desc, qty, t.get(r, "uom"), unit, ext,
                         sup if isinstance(sup, str) else None, t.get(r, "origin"), t.get(r, "hs"), t.doc_id, t.sheet))
            con.execute("INSERT OR IGNORE INTO products(pn, doc_id) VALUES (?,?)", (pn, t.doc_id))
            snip = t.snippet(r)
            if desc:
                ctx.item_desc.setdefault(item, desc)
                db.add_fact(con, item, "description", desc, t.doc_id, t.sheet, snip, 0.9, extractor="table:bom")
            if isinstance(sup, str) and not looks_like_code(sup):
                ctx.item_supplier.setdefault(item, sup)
                db.add_fact(con, item, "supplier", sup, t.doc_id, t.sheet, snip, 0.9, extractor="table:bom")
            if t.get(r, "hs"):
                db.add_fact(con, item, "hs", t.get(r, "hs"), t.doc_id, t.sheet, snip, 0.6, extractor="table:bom",
                            kind="claim")
            if t.get(r, "origin"):
                db.add_fact(con, item, "origin", t.get(r, "origin"), t.doc_id, t.sheet, snip, 0.5,
                            extractor="table:bom", kind="claim")
        if t.get(t.rows[0], "rev") if t.rows else None:
            db.add_fact(con, str(t.get(t.rows[0], "parent") or ctx_pn), "bom_rev", t.get(t.rows[0], "rev"),
                        t.doc_id, t.sheet, f"{source}: rev {t.get(t.rows[0], 'rev')}", 0.9, extractor="table:bom")

    for t in by_kind["receiving"] + by_kind["purchases"]:
        for r in t.rows:
            item = t.get(r, "item")
            if not looks_like_code(item):
                continue
            item = str(item)
            sup = ctx.party(t.get(r, "supplier")) if t.get(r, "supplier") else None
            snip = t.snippet(r)
            d = str(t.get(r, "date") or "")[:10]
            lot = t.get(r, "lot") if t.kind == "receiving" else None
            what = "received" if t.kind == "receiving" else "purchased"
            db.add_fact(con, item, what, f"{d} · {ctx.prof.short(sup) if sup else '?'} · {norm(t.get(r, 'qty'))} "
                        f"{norm(t.get(r, 'uom'))} · {norm(t.get(r, 'invoice') or t.get(r, 'po'))}"
                        + (f" · lot {lot}" if lot else ""), t.doc_id, t.sheet, snip, 0.9, extractor=f"table:{t.kind}")
            if sup:
                db.add_fact(con, item, f"{what}_from", sup, t.doc_id, t.sheet, snip, 0.9, extractor=f"table:{t.kind}")
            if lot:
                lot = str(lot).strip()
                ctx.lots.add(lot)
                db.add_fact(con, f"LOT:{lot}", "input", item, t.doc_id, t.sheet, snip, 0.95, extractor="table:receiving")
                db.add_fact(con, f"LOT:{lot}", "received", d, t.doc_id, t.sheet, snip, 0.95, extractor="table:receiving")
                if sup:
                    db.add_fact(con, f"LOT:{lot}", "supplier", sup, t.doc_id, t.sheet, snip, 0.9,
                                extractor="table:receiving")
            if t.get(r, "origin"):
                db.add_fact(con, item, "origin", t.get(r, "origin"), t.doc_id, t.sheet, snip, 0.4,
                            extractor=f"table:{t.kind}", kind="claim")
            if t.get(r, "note"):
                db.add_fact(con, item, f"{t.kind}_note", t.get(r, "note"), t.doc_id, t.sheet, snip, 0.9,
                            extractor=f"table:{t.kind}")
            if t.get(r, "description"):
                ctx.item_desc.setdefault(item, t.get(r, "description"))
                db.add_fact(con, item, "description", t.get(r, "description"), t.doc_id, t.sheet, snip, 0.8,
                            extractor=f"table:{t.kind}")

    for t in by_kind["origin_claims"]:
        for r in t.rows:
            item = t.get(r, "item")
            if looks_like_code(item) and t.get(r, "origin"):
                db.add_fact(con, str(item), "origin", t.get(r, "origin"), t.doc_id, t.sheet, t.snippet(r), 0.5,
                            extractor="table:origin_claims", kind="claim")

    for t in by_kind["supplier_list"]:
        listed = []
        for r in t.rows:
            name = t.get(r, "supplier")
            if not name or not isinstance(name, str) or len(name) < 4:
                continue
            p = ctx.party(name)
            listed.append(p)
            snip = t.snippet(r)
            db.add_fact(con, p, "supplier_list_status", t.get(r, "status") or "listed", t.doc_id, t.sheet, snip, 0.9,
                        extractor="table:supplier_list")
            if t.get(r, "cert_status"):
                db.add_fact(con, p, "cert_status_claim", t.get(r, "cert_status"), t.doc_id, t.sheet, snip, 0.8,
                            extractor="table:supplier_list", kind="claim")
        db.add_fact(con, "SUPPLIER_LIST", "approved", "|".join(listed), t.doc_id, t.sheet,
                    f"{t.doc_id.rsplit('/', 1)[-1]}: {len(listed)} suppliers", 0.95, extractor="table:supplier_list")

    for t in by_kind["passport_draft"]:
        m = code_regex(ctx.products).search(t.doc_id + " " + t.title) if ctx.products else None
        pn = m.group(1) if m else "UNKNOWN"
        for r in t.rows:
            f, v = t.get(r, "field"), t.get(r, "value")
            if f:
                db.add_fact(con, f"DRAFT:{pn}", str(f), v, t.doc_id, t.sheet, t.snippet(r), 0.7,
                            extractor="table:passport_draft", kind="claim")

    for t in by_kind["drawing_register"]:
        for r in t.rows:
            pn, upd = t.get(r, "product"), t.get(r, "erp_updated")
            if looks_like_code(pn) and upd and fold(upd).startswith(("no", "non", "pending", "n")):
                db.add_fact(con, str(pn), "erp_bom_updated", f"{upd} (drawing {t.get(r, 'drawing')} "
                            f"rev {t.get(r, 'rev')})", t.doc_id, t.sheet, t.snippet(r), 0.9,
                            extractor="table:drawing_register")


# ====================================================================== documents

def _signals(text):
    t = fold(text)
    return {k for k, pats in DOC_SIGNALS.items() if any(re.search(p, t) for p in pats)}


def extract_documents(ctx):
    con = ctx.con
    prof = ctx.prof
    items_re, prods_re = code_regex(ctx.items), code_regex(ctx.products)
    lots_re = code_regex(ctx.lots)
    for d in relevant_docs(con):
        if d["ext"] in (".xlsx", ".csv"):
            continue
        pages = doc_pages(con, d["id"])
        full = "\n".join(t for _, t in pages)
        if not full.strip():
            continue
        did, role, author = d["id"], d["author_role"], d["author"]
        third = role not in ("self",)
        sig = _signals(full)
        kind = "evidence" if third and role != "customer" else "claim"
        for pg, text in pages:
            lines = text.splitlines()
            # ---- origin certifications
            if "origin_certification" in sig and pg == 1:
                _origin_cert(ctx, d, full, items_re, prods_re)
            # ---- item-level origin statements in third-party documents
            if third and role != "customer" and items_re:
                doc_origin = None
                for after, line in labeled(text, "origin"):
                    cc = country_code(after)
                    if cc or is_unknown_origin(after[:40]):
                        doc_origin = (cc or "unknown", line)
                        break
                for i, line in enumerate(lines):
                    for m in items_re.finditer(line):
                        item = m.group(1)
                        seg = fold(" ".join(lines[i:i + 3]))
                        cc = country_code(fold(line)[m.end():]) if "origin_certification" not in sig else None
                        if is_unknown_origin(seg) and ("supplier_declaration" in sig or "distributor" in sig):
                            db.add_fact(con, item, "origin", "unknown", did, pg, norm(" ".join(lines[i:i + 2])),
                                        0.9, extractor="doc:declaration")
                        elif cc:
                            db.add_fact(con, item, "origin", cc_name(cc, line), did, pg, norm(line), 0.85,
                                        extractor="doc:line")
                        elif doc_origin and "origin_certification" not in sig:
                            db.add_fact(con, item, "origin", doc_origin[0] if doc_origin[0] == "unknown"
                                        else cc_name(doc_origin[0], doc_origin[1]), did, pg, doc_origin[1], 0.8,
                                        extractor="doc:label")
            if "distributor" in sig and author:
                db.add_fact(con, author, "certifies_origin", "no (distributor, origin not certified)", did, pg,
                            _line_with(text, r"does not certify|distributor"), 0.9, extractor="doc:declaration")
            # ---- lots / heats (mill certificates, lot certificates)
            if third and "mill_certificate" in sig:
                _lot_doc(ctx, d, pg, text, items_re)
            # ---- per-lot environmental tables in spec sheets
            if lots_re:
                for line in lines:
                    m = lots_re.search(line)
                    if m and "%" in line and re.search(r"co2", line, re.I):
                        lot = m.group(1)
                        rec = re.search(r"(\d+(?:[.,]\d+)?)\s*%", line)
                        co2 = re.search(r"(\d+(?:[.,]\d+)?)\s*kg\s*CO2e?\s*/\s*kg", line, re.I)
                        if rec:
                            db.add_fact(con, f"LOT:{lot}", "recycled_pct", rec.group(1).replace(",", "."), did, pg,
                                        norm(line), 0.9, extractor="doc:lot_table", unit="%")
                        if co2:
                            db.add_fact(con, f"LOT:{lot}", "carbon_kgco2e_per_kg", co2.group(1).replace(",", "."),
                                        did, pg, norm(line), 0.9, extractor="doc:lot_table")
            for line in lines:
                fl = fold(line)
                if re.search(r"typi(cal|que|co)", fl) and re.search(r"(not apply|ne s'appliquent pas|no aplica)", fl):
                    db.add_fact(con, author or "?", "typical_values_warning", norm(line), did, pg, norm(line), 0.9,
                                extractor="doc:spec")
            # ---- quality / process certificates
            if role in ("supplier", "unknown") and "quality_certificate" in sig and pg == 1 and re.search(
                    r"certif(?:y|ies) that|this is to certify|atteste|certifica que|has been assessed|"
                    r"certificate of (?:registration|company certification)|certificat d'enregistrement|"
                    r"renouvellement|renewal", fold(full)):
                _quality_cert(ctx, d, full)
            # ---- what the company says about itself
            if role == "self":
                _claims(ctx, d, pg, text)
            # ---- HS codes stated next to product codes (POs, acknowledgements, notes)
            if prods_re and not ("origin_certification" in sig and role == "self"):
                for i, line in enumerate(lines):
                    for m in prods_re.finditer(line):
                        seg = line[m.end():] + " " + (lines[i + 1] if i + 1 < len(lines) else "")
                        h = HS_RE.search(seg)
                        if h:
                            db.add_fact(con, m.group(1), "hs_stated", h.group(1), did, pg, norm(line), 0.8,
                                        extractor=f"doc:{role}", kind="claim")
            # ---- product mass on drawings / spec sheets
            if prods_re and role == "self":
                head = did + " " + text[:600]
                pm = prods_re.search(head)
                mm = re.search(r"(?:mass|masse|net weight|peso neto|weight)\s*[:=]?\s*([\d]+[.,]\d+)\s*kg", text, re.I)
                if pm and mm:
                    db.add_fact(con, pm.group(1), "mass_kg", mm.group(1).replace(",", "."), did, pg,
                                _line_with(text, re.escape(mm.group(0))), 0.9, extractor="doc:drawing")
            # ---- engineering change not carried into the ERP
            if prods_re:
                for line in lines:
                    if re.search(r"erp\b.{0,40}(pending|not updated|\[x\] no)", line, re.I) or \
                            (re.search(r"erp bom updated", line, re.I) and re.search(r"\[x\]\s*no|pending", text, re.I)):
                        for pm in set(prods_re.findall(text[:800])):
                            db.add_fact(con, pm, "erp_bom_updated", "pending", did, pg, norm(line), 0.9,
                                        extractor="doc:ecn")
                        break
            # ---- customer asks for lot-level data
            if role == "customer" and re.search(r"(actual|specific)\s+(\w+\s+)?lots?\b", fold(text)):
                for pm in set(prods_re.findall(full) if prods_re else []):
                    db.add_fact(con, pm, "customer_requirement", "Lot-level values with supplier source documents",
                                did, pg, _line_with(text, r"lots?\b"), 0.9, extractor="doc:customer")
                cust_products = [r["pn"] for r in con.execute("SELECT pn FROM products WHERE customer=?", (author,))]
                for pm in cust_products:
                    db.add_fact(con, pm, "customer_requirement", "Lot-level values with supplier source documents",
                                did, pg, _line_with(text, r"lots?\b"), 0.9, extractor="doc:customer")
            # ---- tax lines on supplier invoices
            if third and re.search(r"\b(invoice|facture|factura)\b", fold(text[:400])):
                taxes = sorted(set(re.findall(r"\b(HST|GST|PST|QST|TPS|TVQ|TVH|IVA|VAT)\b", text)))
                if taxes and author:
                    db.add_fact(con, author, "tax_on_invoice", "+".join(taxes), did, pg,
                                _line_with(text, taxes[-1]), 0.8, extractor="doc:invoice")


def cc_name(cc, raw=""):
    """Readable country name; keeps sub-national detail such as 'Canada (Québec)' when present."""
    from .lexicon import COUNTRY_NAMES
    name = COUNTRY_NAMES.get(cc, cc)
    if cc == "CA" and re.search(r"qu[ée]bec|\bQC\b", str(raw), re.I):
        name = "Canada (Québec)"
    return name


def _line_with(text, pat):
    for line in text.splitlines():
        if re.search(pat, line, re.I):
            return norm(line)
    return ""


def _origin_cert(ctx, d, text, items_re, prods_re):
    con, prof, did = ctx.con, ctx.prof, d["id"]
    subj = "CERT:" + did.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    ft = fold(text)
    exp_seg = ""
    m = re.search(r"exporter", ft)
    if m:
        exp_seg = ft[m.start():m.start() + 300]
    if d["author_role"] == "customer" or d["ext"] in (".eml", ".docx"):
        return  # requests, procedures and emails that mention certificates are not certificates
    outgoing = d["author_role"] == "self"
    if outgoing and not (prods_re and prods_re.search(text)):
        return
    frm = to = None
    m = re.search(r"from (20\d\d-\d\d-\d\d) to (20\d\d-\d\d-\d\d)", ft)
    if m:
        frm, to = m.groups()
    for after, _ in labeled(text, "valid_to"):
        dm = DATE_RE.search(after)
        if dm and not to:
            to = dm.group(1)
    for after, _ in labeled(text, "valid_from"):
        dm = DATE_RE.search(after)
        if dm and not frm:
            frm = dm.group(1)
    snip = _line_with(text, r"blanket|period|from 20")
    db.add_fact(con, subj, "direction", "outgoing" if outgoing else "incoming", did, 1, snip, 0.9, extractor="doc:cusma")
    if frm:
        db.add_fact(con, subj, "valid_from", frm, did, 1, snip, 0.9, extractor="doc:cusma")
    if to:
        db.add_fact(con, subj, "valid_to", to, did, 1, snip, 0.9, extractor="doc:cusma")
    imp = re.search(r"importer\s*(?:details)?\s*[:\n]?(.{0,250})", text, re.I | re.S)
    if imp:
        p = prof.match(imp.group(1))
        if p:
            db.add_fact(con, subj, "importer", p, did, 1, norm(imp.group(1))[:160], 0.85, extractor="doc:cusma")
    cert = re.search(r"certifier[^\n]*\n?([^\n]{0,200})", text, re.I)
    if cert:
        who = re.sub(r"(?i)^.*?certifier\s*[:.]?\s*", "", norm(cert.group(0)))
        who = re.split(r"(?i)\b(?:exporter|importer|producer)\s*:", who)[0].strip(" :.,")
        db.add_fact(con, subj, "certifier", who[:160], did, 1, norm(cert.group(0))[:200], 0.8, extractor="doc:cusma")
    if outgoing and prods_re:
        found = list(dict.fromkeys(prods_re.findall(text)))
        for pn in found:
            block = text.split(pn, 1)[1]
            nxt = prods_re.search(block)
            block = block[:nxt.start()] if nxt else block[:300]
            h = HS_RE.search(block)
            db.add_fact(con, subj, "covers", pn, did, 1, norm(pn + block)[:200], 0.9, extractor="doc:cusma")
            db.add_fact(con, pn, "hs_on_certificate", h.group(1) if h else "(blank)", did, 1, norm(pn + block)[:200],
                        0.9, extractor="doc:cusma", kind="claim")
        return
    # incoming: goods lines -> items
    supplier = d["author"]
    lines = text.splitlines()
    for i, line in enumerate(lines):
        h = HS_RE.search(line)
        if not h:
            continue
        block = " ".join(lines[max(0, i - 1):i + 2])
        cc = country_code(fold(line[h.end():]))
        crit = re.search(r"\b([A-D])\b", line[h.end():])
        item = None
        if items_re:
            m = items_re.search(block)
            item = m.group(1) if m else None
        if not item:
            item = _match_by_description(ctx, block, supplier)
        if item and cc:
            db.add_fact(ctx.con, item, "origin", cc_name(cc, line), did, 1, norm(block)[:220], 0.95, extractor="doc:cusma")
            db.add_fact(ctx.con, item, "origin_certificate", subj, did, 1, norm(block)[:220], 0.95, extractor="doc:cusma")
            if to:
                db.add_fact(ctx.con, item, "origin_certificate_valid_to", to, did, 1, norm(block)[:220], 0.95,
                            extractor="doc:cusma")
            db.add_fact(ctx.con, item, "hs_supplier", h.group(1), did, 1, norm(block)[:220], 0.9, extractor="doc:cusma")
            if crit:
                db.add_fact(ctx.con, item, "origin_criterion", crit.group(1), did, 1, norm(block)[:220], 0.8,
                            extractor="doc:cusma")


def _match_by_description(ctx, text, supplier=None):
    toks = set(re.findall(r"[a-z0-9]+", fold(text)))
    best, score = None, 0
    for item, desc in ctx.item_desc.items():
        if supplier and ctx.item_supplier.get(item) and ctx.item_supplier[item] != supplier:
            continue
        s = len(toks & set(re.findall(r"[a-z0-9]+", fold(desc))))
        if s > score:
            best, score = item, s
    return best if score >= 3 else None


def _lot_doc(ctx, d, pg, text, items_re):
    con, did = ctx.con, d["id"]
    lot = None
    for after, _ in labeled(text, "lot", 40):
        m = re.search(r"\b((?=[a-z0-9-]*\d)[a-z0-9][a-z0-9-]{3,11})\b", after)
        if m:
            lot = m.group(1).upper()
            break
    if (not lot or lot not in ctx.lots) and ctx.lots:
        known = code_regex(ctx.lots).search(text)  # OCR can scramble labels: fall back to lots we received
        if known:
            lot = known.group(1)
    if not lot:
        return
    subj = f"LOT:{lot}"
    ctx.lots.add(lot)
    origin = None
    for after, line in labeled(text, "origin", 120):
        cc = country_code(after)
        if cc:
            origin = (cc, line)
            break
    if origin:
        db.add_fact(con, subj, "origin", cc_name(origin[0], origin[1]), did, pg, origin[1], 0.9,
                    extractor="doc:mill_cert")
    for after, line in labeled(text, "recycled", 40):
        m = re.search(r"(\d+(?:[.,]\d+)?)\s*%", after)
        if m:
            db.add_fact(con, subj, "recycled_pct", m.group(1).replace(",", "."), did, pg, line, 0.9,
                        extractor="doc:mill_cert", unit="%")
            break
    co2 = re.search(r"(\d+(?:[.,]\d+)?)\s*kg\s*CO2e?\s*/\s*kg", text, re.I)
    if co2:
        db.add_fact(con, subj, "carbon_kgco2e_per_kg", co2.group(1).replace(",", "."), did, pg,
                    _line_with(text, r"CO2"), 0.85, extractor="doc:mill_cert")
    if d["author"]:
        db.add_fact(con, subj, "supplier", d["author"], did, pg, "", 0.8, extractor="doc:mill_cert")
    if items_re:
        for item in set(items_re.findall(text)):
            db.add_fact(con, subj, "input", item, did, pg, _line_with(text, re.escape(item)), 0.9,
                        extractor="doc:mill_cert")
    note = re.search(r"(remarque|note|remark|observaci[oó]n)\s*:?\s*([^\n]{10,160})", text, re.I)
    if note:
        db.add_fact(con, subj, "note", norm(note.group(2)), did, pg, norm(note.group(0)), 0.8, extractor="doc:mill_cert")


def _quality_cert(ctx, d, text):
    con, prof, did = ctx.con, ctx.prof, d["id"]
    std = None
    for s in STANDARDS:
        m = re.search(s, text, re.I)
        if m:
            std = m.group(0).upper()
            break
    if not std:
        return
    # the certified organisation: a known party named in the text that is not the issuer
    holder = None
    for name in [prof.self_name] + list(prof.parties):
        if name and name != d["author"] and prof.match(text) and _mentions(prof, name, text):
            holder = name
            break
    holder = holder or d["author"]
    if not holder:
        return
    key = "SELF" if holder == prof.self_name else holder
    to = None
    for after, line in labeled(text, "valid_to"):
        m = DATE_RE.search(after)
        if m:
            to = (m.group(1), line)
            break
    if to:
        db.add_fact(con, key, f"cert:{std}:valid_to", to[0], did, 1, to[1], 0.9, extractor="doc:quality_cert")
    if re.search(r"\b(expired|echu|vencid|lapsed)", fold(text)):
        db.add_fact(con, key, f"cert:{std}:status", "expired", did, 1,
                    _line_with(text, r"expired|échu|vencid|lapsed"), 0.9, extractor="doc:quality_cert")
    scope = [norm(l) for l in text.splitlines() if re.search(r"\b(only|seulement|uniquement|solamente|"
                                                                r"excluding|exclut|no aluminium|no aluminum)\b", l, re.I)]
    if scope:
        db.add_fact(con, key, f"cert:{std}:scope_limit", scope[0], did, 1, scope[0], 0.85, extractor="doc:quality_cert")


def _mentions(prof, name, text):
    p = prof.parties.get(name, {})
    t = fold(text)
    for a in (p.get("aliases") or "").split("|"):
        if a and len(a) >= 5 and "." not in a and fold(a) in t:
            return True
    return False


def _claims(ctx, d, pg, text):
    con, did = ctx.con, d["id"]
    for line in text.splitlines():
        fl = fold(line)
        for kind, pat in CLAIM_PATTERNS:
            m = re.search(pat, fl)
            if m:
                db.add_fact(con, SELF, f"claim:{kind}", norm(m.group(0)), did, pg, norm(line), 0.9,
                            extractor="doc:claim", kind="claim")
        for pat, sev, why in RISK_PHRASES:
            if re.search(pat, fl):
                db.add_fact(con, SELF, f"risk:{sev}", why, did, pg, norm(line), 0.9, extractor="doc:risk",
                            kind="claim")


# ====================================================================== vision observations

def extract_vision(ctx):
    slug = config.DATA_DIR.name.lower()
    path = config.ROOT / "annotations" / f"{slug}.json"
    if not path.exists():
        return
    for o in json.loads(path.read_text())["observations"]:
        if ctx.con.execute("SELECT 1 FROM documents WHERE id=?", (o["doc_id"],)).fetchone():
            db.add_fact(ctx.con, o["subject"], o["attribute"], o["value"], o["doc_id"], 1, o["snippet"],
                        o["confidence"], method="vision", extractor="vision",
                        kind="claim" if "claim" in o["attribute"] else "evidence")


def finish_products(ctx):
    """Customer country -> market (trade agreement partner, EU, domestic)."""
    con, prof = ctx.con, ctx.prof
    for r in con.execute("SELECT pn, customer FROM products").fetchall():
        cc = prof.country(r["customer"]) if r["customer"] else None
        con.execute("UPDATE products SET customer_country=? WHERE pn=?", (cc, r["pn"]))


def extract_all(con, verbose=True):
    for t in ("facts", "bom_lines", "products"):
        con.execute(f"DELETE FROM {t}")
    ctx = Ctx(con)
    extract_tables(ctx)
    ctx.prof = Profile(con)
    extract_documents(ctx)
    extract_vision(ctx)
    finish_products(ctx)
    if verbose:
        n = con.execute("SELECT COUNT(*) FROM facts").fetchone()[0]
        print(f"extract: {n} facts, {len(ctx.products)} products, {len(ctx.items)} inputs, {len(ctx.lots)} lots")
