"""Turn facts into answers a trade person can check, for any manufacturer.

- which products need what (trade-agreement certificate vs EU passport), from the customer's country
- origin per BOM input from evidence (lot/heat level when available), with claims shown beside it
- regional value content as a RANGE (unknowns as best/worst case); indicative tariff-shift test
- HS suggestions with reasoning; passport fields built from the same evidence

None of this is a legal determination.
"""
import re
from collections import defaultdict

from . import config, db
from .lexicon import AGREEMENTS, CONSUMABLE, EU, MATERIALS, country_code, fold, material_of
from .profile import Profile

STATUS_LABEL = {
    "originating": "Evidence supports origin in the agreement area",
    "non_originating": "Non-originating",
    "mixed": "Depends on lot: some lots non-originating",
    "unknown": "Unknown: no reliable origin evidence",
}
BOM_COLS = ("description", "qty", "uom", "unit_cost", "ext_cost", "supplier", "origin_claim", "hs")


def agreement():
    name = config.SETTINGS.get("agreement", "CUSMA")
    return name, AGREEMENTS.get(name, AGREEMENTS["CUSMA"])


def is_consumable(desc):
    t = fold(desc)
    return any(c in t for c in CONSUMABLE)


# ---------------------------------------------------------------- scope

def product(con, pn):
    r = con.execute("SELECT * FROM products WHERE pn=?", (pn,)).fetchone()
    return dict(r) if r else None


def outgoing_certs(con):
    out = {}
    for f in db.facts(con, attribute="direction"):
        if f["value"] == "outgoing":
            s = f["subject"]
            out[s] = {"subject": s, "doc_id": f["doc_id"],
                      "covers": [c["value"] for c in db.facts(con, s, "covers")],
                      "valid_from": (db.facts(con, s, "valid_from") or [{"value": None}])[0]["value"],
                      "valid_to": (db.facts(con, s, "valid_to") or [{"value": None}])[0]["value"],
                      "importer": (db.facts(con, s, "importer") or [{"value": None}])[0]["value"],
                      "certifier": (db.facts(con, s, "certifier") or [{"value": None}])[0]["value"]}
    return out


def trade_products(con):
    """Products that need origin evidence: on an outgoing certificate, or sold into the agreement area."""
    _, area = agreement()
    prof = Profile(con)
    pns = {pn for c in outgoing_certs(con).values() for pn in c["covers"]}
    for r in con.execute("SELECT pn, customer_country FROM products"):
        if r["customer_country"] in area and r["customer_country"] != prof.self_country and bom(con, r["pn"]):
            pns.add(r["pn"])
    return sorted(pns)


def passport_products(con):
    return sorted(r["pn"] for r in con.execute("SELECT pn, customer_country FROM products")
                  if r["customer_country"] in EU and bom(con, r["pn"]))


def cert_for(con, pn):
    for c in outgoing_certs(con).values():
        if pn in c["covers"]:
            return c
    return None


# ---------------------------------------------------------------- BOM

def bom_sources(con, pn):
    rows = con.execute("SELECT source, COUNT(*) n FROM bom_lines WHERE product=? GROUP BY source", (pn,)).fetchall()
    scored = []
    for r in rows:
        lines = bom(con, pn, r["source"])
        filled = sum(1 for l in lines for c in BOM_COLS if l.get(c) not in (None, ""))
        scored.append((filled, r["n"], r["source"]))
    return [s for *_, s in sorted(scored, reverse=True)]


def bom(con, pn, source=None):
    if source is None:
        srcs = bom_sources(con, pn)
        if not srcs:
            return []
        source = srcs[0]
    return [dict(r) for r in con.execute(
        "SELECT * FROM bom_lines WHERE product=? AND source=? ORDER BY line", (pn, source))]


# ---------------------------------------------------------------- origin

def _lots(con, item):
    return sorted({f["subject"] for f in db.facts(con, attribute="input") if f["value"] == item
                   and f["subject"].startswith("LOT:")})


def input_origin(con, item, uom=None):
    _, area = agreement()
    ev, claims, notes = [], [], []
    for f in db.facts(con, item, "origin"):
        (claims if f["kind"] == "claim" else ev).append(f)
    for attr in ("origin_claim_stamp",):
        claims += db.facts(con, item, attr)
    ev += db.facts(con, item, "origin_marking")
    units = []
    for lot in _lots(con, item):
        o = db.facts(con, lot, "origin")
        units.append({"id": lot, "country": o[0]["value"] if o else None, "fact": o[0] if o else None,
                      "recycled": (db.facts(con, lot, "recycled_pct") or [{"value": None}])[0]["value"],
                      "co2": (db.facts(con, lot, "carbon_kgco2e_per_kg") or [{"value": None}])[0]["value"],
                      "received": (db.facts(con, lot, "received") or [{"value": None}])[0]["value"]})
        if o:
            ev.append(o[0])
    countries, unknown = set(), False
    for f in ev:
        cc = country_code(f["value"])
        if cc:
            countries.add(cc)
        elif f["attribute"] in ("origin", "origin_marking"):
            unknown = True
    if countries and countries <= area and not unknown:
        status = "originating"
    elif countries and not (countries & area):
        status = "non_originating"
    elif countries - area and countries & area:
        status = "mixed"
    else:
        status = "unknown"
    stock = (uom or "").lower() in ("kg", "lb", "m", "ft") or any(u["country"] for u in units)
    covered = [u for u in units if u["country"]]
    if stock and units and len(covered) < len(units):
        notes.append(f"Origin documents cover {len(covered)} of {len(units)} received lots/heats")
    cert_to = sorted(db.facts(con, item, "origin_certificate_valid_to"), key=lambda f: f["value"], reverse=True)
    if cert_to:
        notes.append(f"Supplier origin certification on file, valid to {cert_to[0]['value']}")
    claim_cc = {country_code(c["value"]) for c in claims} - {None}
    if claim_cc and (not countries or not claim_cc <= countries):
        notes.append("What our records say disagrees with the evidence")
    return {"input": item, "status": status, "label": STATUS_LABEL[status], "countries": sorted(countries),
            "evidence": ev, "claims": claims, "units": units, "notes": notes,
            "cert_valid_to": cert_to[0]["value"] if cert_to else None}


def cusma_analysis(con, pn):
    p = product(con, pn)
    lines = [{**b, "origin": input_origin(con, b["input_pn"], b["uom"]), "consumable": is_consumable(b["description"])}
             for b in bom(con, pn)]
    total = sum(l["ext_cost"] or 0 for l in lines)
    by = defaultdict(float)
    for l in lines:
        by[l["origin"]["status"]] += l["ext_cost"] or 0
    vnm_best = by["non_originating"]
    vnm_worst = by["non_originating"] + by["unknown"] + by["mixed"]
    tv, nc = p.get("price_cad"), p.get("unit_cost")

    def rvc(base, vnm):
        return round(100 * (base - vnm) / base, 1) if base else None

    hs = hs_suggestions(con, pn, lines)
    return {"product": p, "lines": lines, "material_total": round(total, 2),
            "value_by_status": {k: round(v, 2) for k, v in by.items() if v},
            "vnm_best": round(vnm_best, 2), "vnm_worst": round(vnm_worst, 2),
            "rvc_tv": (rvc(tv, vnm_worst), rvc(tv, vnm_best)), "rvc_nc": (rvc(nc, vnm_worst), rvc(nc, vnm_best)),
            "tariff_shift": tariff_shift(lines, hs), "hs": hs, "as_of": config.AS_OF,
            "agreement": agreement()[0], "certificate": cert_for(con, pn), "sources": bom_sources(con, pn)}


def tariff_shift(lines, hs):
    out = []
    for l in lines:
        if l["origin"]["status"] == "originating" or l["consumable"]:
            continue
        h = (l["hs"] or "")[:4]
        out.append({"input": l["input_pn"], "hs": l["hs"], "shift": {c["code"]: (h != c["code"][:4]) for c in hs}})
    return out


def composition(lines):
    mass = defaultdict(float)
    for l in lines:
        m = material_of(l["description"])
        if m and (l["uom"] or "").lower() == "kg" and l["qty"] and not is_consumable(l["description"]):
            mass[m] += l["qty"]
    return dict(mass)


def hs_suggestions(con, pn, lines=None):
    lines = lines if lines is not None else [{**b} for b in bom(con, pn)]
    comp = composition(lines)
    out = []
    if comp:
        main = max(comp, key=comp.get)
        if main == "stainless":
            main_key = "steel"
        else:
            main_key = main
        mat = next(m for m in MATERIALS if m[0] == (main if main != "stainless" else "stainless"))
        parts = ", ".join(f"{k} {v:.2f} kg" for k, v in sorted(comp.items(), key=lambda x: -x[1]))
        why = f"Essential character from the main material by mass in the BOM ({parts})."
        if any(material_of(l["description"]) in ("rubber", "plastic") for l in lines) and main_key != "rubber":
            why += " Rubber/plastic parts are minor components."
        out.append({"code": mat[2], "label": mat[3], "why": why, "confidence": "medium"})
    stated = {}
    for f in db.facts(con, pn, "hs_stated"):
        stated.setdefault(f["value"], f)
    for code, f in stated.items():
        if not out or code != out[0]["code"]:
            role = con.execute("SELECT author_role FROM documents WHERE id=?", (f["doc_id"],)).fetchone()
            who = role["author_role"] if role else "a document"
            out.append({"code": code, "label": f"Stated by {who}",
                        "why": f"{f['doc_id'].rsplit('/', 1)[-1]} uses this code. Machinery-parts headings apply only "
                               "if the part is solely or principally for that machine; needs a broker's opinion."
                        if code.startswith("84") else f"{f['doc_id'].rsplit('/', 1)[-1]} uses this code.",
                        "confidence": "open", "fact": f})
    on_cert = db.facts(con, pn, "hs_on_certificate")
    for h in out:
        h["on_certificate"] = on_cert[0]["value"] if on_cert else None
    return out


# ---------------------------------------------------------------- passport

DRAFT_KEYS = {
    "mass": ["mass", "weight", "masse", "peso"], "al_origin": ["origin of", "origine", "cast", "metal origin"],
    "recycled": ["recycled", "recycle", "reciclado"], "carbon": ["carbon", "co2", "empreinte"],
    "supplier_cert": ["supplier cert", "certificat fournisseur"], "process_cert": ["weld", "soud", "process cert"],
    "lot": ["lot", "batch"], "soc": ["substance", "reach", "rohs", "svhc"], "repair": ["repair", "disassembly"],
    "hs": ["hs code", "hs"], "manufacture": ["country of manufacture", "pays de fabrication"],
    "materials": ["main material", "material"], "name": ["product name"], "ids": ["product id"],
    "maker": ["manufacturer"],
}


def _draft(con, pn):
    out = {}
    for f in db.facts(con, f"DRAFT:{pn}", kind="claim"):
        a = fold(f["attribute"])
        for key, syns in DRAFT_KEYS.items():
            if key not in out and any(s in a for s in syns):
                out[key] = f
                break
    return out


def dpp(con, pn):
    prof = Profile(con)
    p = product(con, pn) or {"pn": pn}
    lines = bom(con, pn)
    draft = _draft(con, pn)
    fields = []

    def add(key, en, fr, value, sources, status="evidence", note=""):
        d = draft.get(key)
        fields.append({"key": key, "en": en, "fr": fr, "value": value, "sources": [s for s in sources if s],
                       "status": status, "note": note, "draft": d["value"] if d else None, "draft_fact": d})

    add("name", "Product", "Produit", p.get("name") or pn, db.facts(con, pn, "name")[:1])
    add("ids", "Identifiers", "Identifiants", " · ".join(str(x) for x in (pn, p.get("customer_pn"), p.get("drawing")) if x),
        db.facts(con, pn, "drawing")[:1])
    add("maker", "Manufacturer", "Fabricant", prof.self_name or "?", [])
    masses = db.facts(con, pn, "mass_kg")
    mvals = sorted({str(float(f["value"])) for f in masses if f["value"]})
    dm = draft.get("mass")
    conflict = dm and mvals and str(dm["value"]) not in mvals and _num(dm["value"]) not in [float(m) for m in mvals]
    add("mass", "Net mass", "Masse nette", f"{mvals[0]} kg" if mvals else "not documented", masses,
        status="conflict" if conflict else ("evidence" if mvals else "gap"),
        note=f"The draft says {dm['value']} kg, but the engineering drawings say {mvals[0]} kg." if conflict else "")
    comp = [f"{l['description']}: {l['qty']:g} {l['uom']}" for l in lines if l["qty"] is not None]
    add("materials", "Materials", "Matériaux", "; ".join(comp),
        [f for l in lines for f in db.facts(con, l["input_pn"], "description")[:1]])

    lots = []
    for l in lines:
        o = input_origin(con, l["input_pn"], l["uom"])
        for u in o["units"]:
            lots.append({**u, "lot": u["id"][4:], "input": l["input_pn"], "material": material_of(l["description"]),
                         "sources": [x for x in [u["fact"]] + db.facts(con, u["id"], "recycled_pct")[:1]
                                     + db.facts(con, u["id"], "carbon_kgco2e_per_kg")[:1]
                                     + db.facts(con, u["id"], "received")[:1] if x]})
    stock = [x for x in lots if x["material"] in ("aluminium", "steel", "stainless", "copper")]
    abroad = [x for x in stock if x["country"] and country_code(x["country"]) not in agreement()[1]]
    origin_val = "; ".join(f"lot {x['lot']} ({x['input']}): " + (x["country"] or "no mill certificate on file")
                           for x in stock) or "no lot records"
    claims = [f for f in db.facts(con, "SELF", "claim:material_origin")]
    note = ""
    if abroad:
        note = ("Batch " + ", ".join(f"{x['lot']} was made in {x['country']}" for x in abroad)
                + (f", but your marketing says “{claims[0]['value']}”" if claims else "")
                + ". Say which batches went into this order.")
    add("al_origin", "Metal: where it was melted / cast", "Métal : pays de coulée", origin_val,
        [s for x in stock for s in x["sources"][:1]],
        status="conflict" if abroad and (draft.get("al_origin") or claims) else ("needs_review" if stock else "gap"),
        note=note or ("Some batches have no mill certificate." if any(not x["country"] for x in stock) else ""))
    recs = [float(x["recycled"]) for x in stock if x["recycled"] not in (None, "")]
    req = db.facts(con, pn, "customer_requirement")
    dr = draft.get("recycled")
    drv = _pct(dr["value"]) if dr else None
    rec_conflict = drv is not None and recs and not (min(recs) <= drv <= max(recs))
    add("recycled", "Recycled content", "Contenu recyclé",
        (f"{min(recs):g} %" if min(recs) == max(recs) else f"{min(recs):g}–{max(recs):g} % depending on lot")
        if recs else "not documented",
        [s for x in stock for s in x["sources"][1:2]],
        status="conflict" if rec_conflict else ("needs_review" if recs else "gap"),
        note=(f"The draft gives one number ({draft['recycled']['value']}), but it differs by batch. " if draft.get("recycled") else "")
             + ("Your customer asked for the number for each batch." if req else ""))
    metal_kg = sum(l["qty"] or 0 for l in lines if (l["uom"] or "").lower() == "kg" and not is_consumable(l["description"]))
    co2 = [(x["lot"], float(x["co2"])) for x in stock if x["co2"]]
    add("carbon", "Carbon footprint (material, cradle-to-gate)", "Empreinte carbone (matière)",
        "; ".join(f"lot {lot}: {v:g} kg CO2e/kg → {v * metal_kg:.1f} kg CO2e per part" for lot, v in co2) or
        "not documented", [s for x in stock for s in x["sources"][2:3]], status="needs_review" if co2 else "gap",
        note=f"Based on {metal_kg:.2f} kg of metal per part, not counting your own processing." if co2 else "")
    add("manufacture", "Country of manufacture", "Pays de fabrication", prof.self_country or "?", [])
    hs = hs_suggestions(con, pn, lines)
    add("hs", "HS code (suggested)", "Code SH (suggéré)", f"{hs[0]['code']} — {hs[0]['label']}" if hs else "?", [],
        status="needs_review", note="Our suggestion; a customs broker confirms it.")
    # supplier certifications for the suppliers in this BOM
    sup_vals, sup_src, sup_bad = [], [], False
    for s in sorted({l["supplier"] for l in lines if l["supplier"]}):
        for f in db.facts(con, s):
            if f["attribute"].startswith("cert:") and f["attribute"].endswith(":valid_to"):
                std = f["attribute"].split(":")[1]
                st = db.facts(con, s, f"cert:{std}:status")
                expired = f["value"] < config.AS_OF or (st and st[0]["value"] == "expired")
                sup_bad |= expired
                sup_vals.append(f"{prof.short(s)} {std}: {'EXPIRED ' if expired else 'valid to '}{f['value']}")
                sup_src.append(f)
                break
    add("supplier_cert", "Supplier certifications", "Certifications des fournisseurs",
        "; ".join(sup_vals) or "none on file", sup_src,
        status="conflict" if sup_bad and draft.get("supplier_cert") and "valid" in fold(draft["supplier_cert"]["value"])
        else ("needs_review" if sup_vals else "gap"),
        note="The draft says a certificate is valid, but it has expired." if sup_bad and draft.get("supplier_cert") else "")
    main = max(composition(lines).items(), key=lambda x: x[1])[0] if composition(lines) else None
    pc_vals, pc_src, mismatch = [], [], False
    for f in db.facts(con, "SELF"):
        if f["attribute"].startswith("cert:") and f["attribute"].endswith((":scope_limit", ":valid_to")):
            std = f["attribute"].split(":")[1]
            if f["attribute"].endswith(":scope_limit"):
                if main and main not in fold(f["value"]).split("only")[0] and "only" in fold(f["value"]):
                    mismatch = True
                pc_vals.append(f"{std} scope: {f['value'][-80:]}")
            else:
                pc_vals.append(f"{std} valid to {f['value']}")
            pc_src.append(f)
    add("process_cert", "Manufacturer certifications", "Certifications du fabricant", "; ".join(pc_vals) or "none on file",
        pc_src, status="needs_review",
        note=f"This certificate doesn’t cover {main} work, so don’t quote it for this product." if mismatch else "")
    add("repair", "Repair / disassembly", "Réparation / démontage",
        draft["repair"]["value"] if draft.get("repair") else "not documented",
        [draft["repair"]] if draft.get("repair") else [], status="needs_review" if draft.get("repair") else "gap")
    add("lot", "Lot traceability for this order", "Traçabilité des lots", "not recorded", [], status="gap",
        note="Write down which batches go into this order before sending the passport.")
    soc = [f for f in db.facts(con, attribute="description") if re.search(r"reach|rohs|svhc", fold(f["value"]))]
    add("soc", "Substances of concern", "Substances préoccupantes",
        "declaration on file" if soc else "no declaration on file", soc[:1], status="needs_review" if soc else "gap")
    return {"product": p, "fields": fields, "lots": stock}


def _pct(v):
    """'25 %' -> 25, 0.3 -> 30, '30' -> 30"""
    n = _num(re.sub(r"[^\d.,]", "", str(v)).replace(",", ".")) if v not in (None, "") else None
    if n is None:
        return None
    return n * 100 if n <= 1 and "%" not in str(v) else n


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None
