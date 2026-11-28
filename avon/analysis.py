"""Step 4: turn facts into answers a trade person can check.

- origin assessment per BOM input (evidence vs. claims, lot/heat level)
- regional value content as a RANGE (unknowns as best/worst case)
- indicative tariff-shift check and HS suggestions with reasoning

None of this is a legal determination. It shows the evidence and where it runs out.
"""
from collections import defaultdict

from . import db
from .config import AS_OF, USMCA, country_code

# Origin is driven by evidence facts; claims are shown next to them but never decide.
STATUS_LABEL = {
    "originating": "Evidence supports CUSMA origin",
    "non_originating": "Non-originating (outside CUSMA)",
    "mixed": "Depends on lot: some lots non-originating",
    "unknown": "Unknown: no reliable origin evidence",
}


def _linked(con, prefix, ipn):
    """Lots/heats that were received or certified as this input."""
    return sorted({f["subject"] for f in con.execute(
        "SELECT subject FROM facts WHERE subject LIKE ? AND attribute='input' AND value=? AND status!='rejected'",
        (prefix + "%", ipn))})


def input_origin(con, ipn):
    ev, claims, notes = [], [], []
    for f in db.facts(con, ipn, "origin"):
        (claims if f["kind"] == "claim" else ev).append(f)
    for f in db.facts(con, ipn, "origin_claim_stamp"):
        claims.append(f)
    for f in db.facts(con, ipn, "origin_marking"):
        ev.append(f)
    # Lot / heat level evidence
    units = []
    for prefix, attr in (("HEAT:", "melt_country"), ("LOT:", "cast_country")):
        if not ipn.startswith("RM-"):
            continue  # lot numbers on fasteners are quality lots, not origin units
        for subj in _linked(con, prefix, ipn):
            src = db.facts(con, subj, attr)
            units.append({"id": subj, "country": src[0]["value"] if src else None,
                          "fact": src[0] if src else None})
            if src:
                ev.append(src[0])
    countries = set()
    unknown_evidence = False
    for f in ev:
        cc = country_code(f["value"])
        if cc:
            countries.add(cc)
        elif f["attribute"] in ("origin", "origin_marking"):
            unknown_evidence = True
    cert = db.facts(con, ipn, "cusma_cert")
    cert_to = db.facts(con, ipn, "cusma_cert_valid_to")

    if countries and countries <= USMCA and not unknown_evidence:
        status = "originating"
    elif countries and not (countries & USMCA):
        status = "non_originating"
    elif countries - USMCA and countries & USMCA:
        status = "mixed"
    else:
        status = "unknown"
    covered = [u for u in units if u["country"]]
    if units and len(covered) < len(units):
        notes.append(f"Origin documents cover {len(covered)} of {len(units)} received "
                     f"{'heats' if units[0]['id'].startswith('HEAT') else 'lots'}")
    if cert:
        notes.append(f"Supplier CUSMA certification on file, valid to {cert_to[0]['value'] if cert_to else '?'}")
    claim_cc = {country_code(c["value"]) for c in claims} - {None}
    if claim_cc and countries and not claim_cc <= countries:
        notes.append("Internal claims disagree with the evidence")
    return {"input": ipn, "status": status, "label": STATUS_LABEL[status],
            "countries": sorted(countries), "evidence": ev, "claims": claims,
            "units": units, "notes": notes, "cert_valid_to": cert_to[0]["value"] if cert_to else None}


def bom(con, product, source="engineering"):
    return [dict(r) for r in con.execute(
        "SELECT * FROM bom_lines WHERE product=? AND source=? ORDER BY line", (product, source))]


def product(con, pn):
    r = con.execute("SELECT * FROM products WHERE pn=?", (pn,)).fetchone()
    return dict(r) if r else None


def cusma_analysis(con, pn):
    p = product(con, pn)
    lines = []
    for b in bom(con, pn):
        o = input_origin(con, b["input_pn"])
        lines.append({**b, "origin": o})
    total = sum(l["ext_cost"] or 0 for l in lines)
    by = defaultdict(float)
    for l in lines:
        by[l["origin"]["status"]] += l["ext_cost"] or 0
    vnm_best = by["non_originating"]
    vnm_worst = by["non_originating"] + by["unknown"] + by["mixed"]
    tv, nc = p["price_cad"], p["unit_cost"]

    def rvc(base, vnm):
        return round(100 * (base - vnm) / base, 1) if base else None

    return {
        "product": p, "lines": lines, "material_total": round(total, 2),
        "value_by_status": {k: round(v, 2) for k, v in by.items()},
        "vnm_best": round(vnm_best, 2), "vnm_worst": round(vnm_worst, 2),
        "rvc_tv": (rvc(tv, vnm_worst), rvc(tv, vnm_best)),
        "rvc_nc": (rvc(nc, vnm_worst), rvc(nc, vnm_best)),
        "tariff_shift": tariff_shift(con, pn, lines),
        "hs": hs_suggestions(con, pn, lines),
        "as_of": AS_OF,
    }


def tariff_shift(con, pn, lines):
    """Indicative only: does every non-originating/unknown input sit in a different HS heading
    than the product candidates? The product-specific rule must still be confirmed."""
    cands = [h["code"] for h in hs_suggestions(con, pn, lines)]
    out = []
    for l in lines:
        if l["origin"]["status"] == "originating":
            continue
        hs = (l["hs"] or "")[:4]
        out.append({"input": l["input_pn"], "hs": l["hs"],
                    "shift": {c: (hs != c[:4]) for c in cands}})
    return out


def hs_suggestions(con, pn, lines=None):
    lines = lines if lines is not None else [{**b, "origin": None} for b in bom(con, pn)]
    steel_kg = sum(l["qty"] for l in lines if l["uom"] == "kg" and l["input_pn"].startswith("RM-STL"))
    al_kg = sum(l["qty"] for l in lines if l["uom"] == "kg" and l["input_pn"].startswith("RM-AL"))
    ss_kg = sum(l["qty"] for l in lines if l["uom"] == "kg" and l["input_pn"].startswith("RM-SS"))
    has_rubber = any("rubber" in (l["description"] or "").lower() for l in lines)
    on_cert = db.facts(con, pn, "hs_on_certificate")
    on_po = db.facts(con, pn, "hs_customer_po")
    out = []
    if al_kg > steel_kg + ss_kg:
        out.append({"code": "7616.99", "label": "Other articles of aluminium",
                    "why": f"Aluminium is the main material by mass (~{al_kg:.2f} kg aluminium in the BOM).",
                    "confidence": "medium"})
    else:
        why = (f"Welded bracket whose essential character comes from steel (~{steel_kg + ss_kg:.1f} kg iron/steel "
               f"vs {al_kg:.2f} kg aluminium in the BOM)")
        if has_rubber:
            why += "; rubber isolators and fasteners are minor components"
        out.append({"code": "7326.90", "label": "Other articles of iron or steel", "why": why + ".",
                    "confidence": "medium"})
    if on_po:
        out.append({"code": on_po[0]["value"], "label": "Parts of machinery of heading 84.28 (customer's view)",
                    "why": "Customer PO uses this code. Applies only if the part is shown to be solely or principally "
                           "for the customer's conveyor/handling machinery. Needs a broker's opinion.",
                    "confidence": "open", "fact": on_po[0]})
    for h in out:
        h["on_certificate"] = on_cert[0]["value"] if on_cert else None
    return out


def dpp(con, pn="AMB-230"):
    """Build passport fields from evidence; compare with the internal draft (claims)."""
    draft = {f["attribute"]: f for f in db.facts(con, "DPP:AMB-230", kind="claim")}
    p = product(con, pn)
    lines = bom(con, pn)
    fields = []

    def add(key, label_en, label_fr, value, sources, status="evidence", note="", draft_key=None):
        d = draft.get(draft_key) if draft_key else None
        fields.append({"key": key, "en": label_en, "fr": label_fr, "value": value, "sources": sources,
                       "status": status, "note": note,
                       "draft": d["value"] if d else None, "draft_fact": d})

    mass = db.facts(con, pn, "mass_kg")
    add("name", "Product", "Produit", p["name"], db.facts(con, pn, "drawing")[:1], draft_key="Product name")
    add("ids", "Identifiers", "Identifiants", f"{pn} · {p['customer_pn']} · {p['drawing']}",
        db.facts(con, pn, "drawing")[:1], draft_key="Product ID")
    add("maker", "Manufacturer", "Fabricant",
        "Avonbrook Precision Works (Example) Inc., 77 Millrace Industrial Road, Stratford, ON, Canada", [],
        draft_key="Manufacturer")
    mvals = sorted({f["value"] for f in mass})
    draft_mass = draft.get("Mass (net)")
    add("mass", "Net mass", "Masse nette", f"{mvals[0]} kg" if mvals else "?", mass,
        status="conflict" if draft_mass and str(draft_mass["value"]) not in mvals else "evidence",
        note=(f"Internal draft says {draft_mass['value']} kg; drawing, spec sheet and BOM say {mvals[0]} kg "
              "(digits transposed)") if draft_mass and str(draft_mass["value"]) not in mvals else "",
        draft_key="Mass (net)")
    comp = []
    for l in lines:
        if l["uom"] == "kg":
            comp.append(f"{l['description']}: {l['qty']} kg")
        else:
            comp.append(f"{l['description']}: {l['qty']:g} {l['uom']}")
    add("materials", "Materials", "Matériaux", "; ".join(comp),
        [f for l in lines for f in db.facts(con, l["input_pn"], "description")[:1]], draft_key="Main material")
    # aluminium lots
    lots = []
    for ipn in [l["input_pn"] for l in lines if l["input_pn"].startswith("RM-AL")]:
        for subj in _linked(con, "LOT:", ipn):
            cast = db.facts(con, subj, "cast_country")
            rec = db.facts(con, subj, "recycled_pct")
            co2 = db.facts(con, subj, "carbon_kgco2e_per_kg")
            lots.append({"lot": subj[4:], "input": ipn,
                         "cast": cast[0]["value"] if cast else None,
                         "recycled": rec[0]["value"] if rec else None,
                         "co2": co2[0]["value"] if co2 else None,
                         "sources": cast[:1] + rec[:1] + co2[:1] + db.facts(con, subj, "received")[:1]})
    imported = [x for x in lots if x["cast"] and country_code(x["cast"]) not in USMCA]
    origin_val = "; ".join(f"lot {x['lot']} ({x['input']}): " + (f"cast in {x['cast']}" if x["cast"]
                           else "no mill certificate on file") for x in lots)
    add("al_origin", "Aluminium: where the metal was cast", "Aluminium : pays de coulée", origin_val,
        [s for x in lots for s in x["sources"][:1]],
        status="conflict" if imported else "needs_review",
        note=("Draft and website say Québec for all aluminium. Lot " + ", ".join(x["lot"] for x in imported) +
              " was cast abroad. The passport must name the lots actually used in this order.") if imported else
        "Cast country missing for some lots.", draft_key="Origin of aluminium")
    recs = [float(x["recycled"]) for x in lots if x["recycled"] is not None]
    add("recycled", "Recycled content", "Contenu recyclé",
        (f"{min(recs):g}–{max(recs):g} % depending on lot" if recs else "unknown"),
        [s for x in lots for s in x["sources"][1:2]],
        status="needs_review",
        note="Customer asked for lot-level values (email 2026-10-21). Draft used a 'typical' 30 % from the 2025 "
             "spec sheet, which the 2026-05 revision says must not be used for imported-billet lots.",
        draft_key="Recycled content")
    co2s = [(x["lot"], float(x["co2"])) for x in lots if x["co2"]]
    al_mass = sum(l["qty"] for l in lines if l["input_pn"].startswith("RM-AL"))
    add("carbon", "Carbon footprint (aluminium, cradle-to-gate)", "Empreinte carbone (aluminium)",
        "; ".join(f"lot {lot}: {v:g} kg CO2e/kg → {v * al_mass:.1f} kg CO2e per part" for lot, v in co2s)
        or "unknown", [s for x in lots for s in x["sources"][2:3]], status="needs_review",
        note=f"Per part = factor × {al_mass:.2f} kg aluminium in BOM (excludes processing). Choose the lot used.",
        draft_key="Carbon footprint - aluminium")
    add("manufacture", "Country of manufacture", "Pays de fabrication", "Canada (Stratford, Ontario)",
        db.facts(con, pn, "drawing")[:1], draft_key="Country of manufacture")
    add("hs", "HS code (suggested)", "Code SH (suggéré)", "7616.99 — other articles of aluminium",
        db.facts(con, "RM-AL-ANG6061", "hs")[:1], status="needs_review", note="Suggested; a person confirms.",
        draft_key="HS code")
    alu_iso = db.facts(con, "Alumarel", "iso9001_valid_to")
    add("supplier_cert", "Aluminium supplier certification", "Certification du fournisseur d'aluminium",
        f"Alumarel ISO 9001 QC-EX-5521 expired {alu_iso[0]['value']}; renewal audit Jan 2027" if alu_iso else "?",
        alu_iso + db.facts(con, "Alumarel", "iso9001_status"),
        status="conflict", note="Draft says 'valid' (copied from the Approved Supplier List).",
        draft_key="Supplier certificates")
    w47 = db.facts(con, "Avonbrook", "csa_w47_1_scope")
    add("welding", "Welding certification", "Certification de soudage",
        "None applicable: Avonbrook's CSA W47.1 certificate covers steel only, AMB-230 is TIG-welded aluminium",
        w47, status="needs_review", note="Do not imply certified aluminium welding: the certificate scope excludes aluminium.",
        draft_key="Welding certification")
    add("repair", "Repair / disassembly", "Réparation / démontage",
        "4 × M6 screws removable with a hex key; welded aluminium body not separable", [],
        status="needs_review", draft_key="Repair / disassembly")
    add("lot", "Lot / batch traceability", "Traçabilité du lot", "Not recorded for SO-26-0388", [],
        status="gap", note="Which aluminium lots go into the 400 pcs must be recorded before the passport is issued.",
        draft_key="Lot / batch reference")
    add("soc", "Substances of concern", "Substances préoccupantes", "Declaration not on file", [],
        status="gap", draft_key="Substances of concern")
    return {"product": p, "fields": fields, "lots": lots}
