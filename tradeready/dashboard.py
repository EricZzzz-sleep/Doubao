"""Numbers for the dashboard and the client portal (no rendering here)."""
import json
from collections import Counter, defaultdict

from . import analysis, config, db
from .profile import Profile

# status palette (dataviz reference): good / warning / serious / critical
STATUS_COLOR = {"originating": "#0aac23", "unknown": "#fbb315", "mixed": "#f18a59", "non_originating": "#dc3c3d"}
STATUS_TEXT = {"originating": "#ffffff", "unknown": "#0b0b0b", "mixed": "#0b0b0b", "non_originating": "#ffffff"}
STATUS_LABEL = {"originating": "Proven origin", "unknown": "Unknown", "mixed": "Mixed by lot",
                "non_originating": "Non-originating"}
RULE_LABEL = {
    "origin_conflict": "Origin claim not supported", "origin_unknown": "No origin evidence",
    "cert_expiry": "Supplier cert ends early", "cert_expired": "Supplier cert expired",
    "evidence_coverage": "Missing mill reports", "rvc_range": "Content depends on unknowns",
    "tariff_shift": "Tariff shift at risk", "hs_conflict": "HS code conflict", "no_certificate": "No certificate yet",
    "cert_process": "Certificate without evidence", "risk_statement": "Risky internal statement",
    "bom_mismatch": "BOM versions disagree", "substitute": "Substitute parts used",
    "unapproved_supplier": "Unapproved supplier", "expired_cert": "Supplier ISO expired",
    "expiring_cert": "Supplier ISO expiring", "marketing_claim": "Marketing claim contradicted",
    "record_conflict": "Record vs mill report", "dpp_conflict": "Passport draft wrong", "dpp_gap": "Passport field missing",
    "invoice_anomaly": "Invoice anomaly", "filename_mismatch": "Misleading file name",
}


def admin_stats(con):
    prof = Profile(con)
    docs = Counter(r["status"] for r in con.execute("SELECT status FROM documents"))
    sev = Counter(r["severity"] for r in con.execute("SELECT severity FROM flags WHERE status='open'"))
    rules = Counter(r["rule"] for r in con.execute("SELECT rule FROM flags WHERE status='open'"))
    reviewed = con.execute("SELECT COUNT(*) FROM flags WHERE status!='open'").fetchone()[0]
    total_flags = con.execute("SELECT COUNT(*) FROM flags").fetchone()[0]
    facts = con.execute("SELECT COUNT(*) FROM facts").fetchone()[0]
    ai = con.execute("SELECT COUNT(*) FROM facts WHERE method='llm'").fetchone()[0]

    products = []
    for pn in analysis.trade_products(con):
        a = analysis.cusma_analysis(con, pn)
        blockers = [f for f in con.execute("SELECT key FROM flags WHERE status='open' AND severity='blocker' "
                                           "AND (product=? OR product IS NULL) AND key NOT LIKE 'dpp:%'", (pn,))]
        segs = [(k, a["value_by_status"].get(k, 0)) for k in ("originating", "mixed", "unknown", "non_originating")]
        products.append({"pn": pn, "name": a["product"].get("name"), "customer": prof.short(a["product"].get("customer")),
                         "country": a["product"].get("customer_country"), "kind": "trade",
                         "rvc": a["rvc_tv"], "total": a["material_total"], "segs": [s for s in segs if s[1] > 0],
                         "blockers": len(blockers), "ready": not blockers})
    for pn in analysis.passport_products(con):
        d = analysis.dpp(con, pn)
        bad = [f for f in d["fields"] if f["status"] in ("conflict", "gap")]
        ok = [f for f in d["fields"] if f["status"] == "evidence"]
        products.append({"pn": pn, "name": d["product"].get("name"), "customer": prof.short(d["product"].get("customer")),
                         "country": d["product"].get("customer_country"), "kind": "passport",
                         "fields_total": len(d["fields"]), "fields_ok": len(ok),
                         "fields_conflict": sum(f["status"] == "conflict" for f in d["fields"]),
                         "fields_gap": sum(f["status"] == "gap" for f in d["fields"]),
                         "blockers": sum(f["status"] == "conflict" for f in bad), "ready": not bad})

    # suppliers: one row per supplier used in a BOM
    sup = defaultdict(lambda: {"inputs": set(), "statuses": Counter(), "value": 0.0})
    for pn in {r["product"] for r in con.execute("SELECT DISTINCT product FROM bom_lines")}:
        for l in analysis.bom(con, pn):
            if not l["supplier"]:
                continue
            s = sup[l["supplier"]]
            if l["input_pn"] not in s["inputs"]:
                s["inputs"].add(l["input_pn"])
                s["statuses"][analysis.input_origin(con, l["input_pn"], l["uom"])["status"]] += 1
            s["value"] += l["ext_cost"] or 0
    listed = set((db.facts(con, "SUPPLIER_LIST", "approved") or [{"value": ""}])[0]["value"].split("|"))
    suppliers = []
    for name, s in sup.items():
        certs = [f for f in db.facts(con, name) if f["attribute"].startswith("cert:") and f["attribute"].endswith(":valid_to")]
        expired = any(f["value"] < config.AS_OF for f in certs)
        open_flags = sum(1 for r in con.execute("SELECT subject FROM flags WHERE status='open'")
                         if r["subject"] in s["inputs"] or r["subject"] == name)
        suppliers.append({"name": prof.short(name), "country": prof.country(name), "inputs": len(s["inputs"]),
                          "statuses": dict(s["statuses"]), "approved": (name in listed) if listed != {""} else None,
                          "cert": ("expired" if expired else "valid") if certs else "none",
                          "flags": open_flags})
    suppliers.sort(key=lambda x: (-x["flags"], x["name"]))

    rule_rows = sorted(((RULE_LABEL.get(k, k), v) for k, v in rules.items()), key=lambda x: -x[1])
    return {"company": prof.self_name, "country": prof.self_country, "docs": docs, "sev": sev, "rules": rule_rows,
            "facts": facts, "ai_facts": ai, "reviewed": reviewed, "total_flags": total_flags,
            "products": products, "suppliers": suppliers, "agreement": analysis.agreement()[0],
            "parties": Counter(p["role"] for p in prof.parties.values())}


def client_view(con, customer):
    """What a customer may see: their products, readiness, passport link. No internal notes or other customers."""
    out = []
    trade, dpp_pns = set(analysis.trade_products(con)), set(analysis.passport_products(con))
    for r in con.execute("SELECT * FROM products WHERE customer=? ORDER BY pn", (customer,)):
        pn = r["pn"]
        item = {"pn": pn, "name": r["name"], "customer_pn": r["customer_pn"], "kind": None}
        if pn in trade:
            a = analysis.cusma_analysis(con, pn)
            open_items = con.execute("SELECT COUNT(*) FROM flags WHERE status='open' AND severity IN ('blocker','warning') "
                                     "AND product=?", (pn,)).fetchone()[0]
            blockers = con.execute("SELECT COUNT(*) FROM flags WHERE status='open' AND severity='blocker' AND "
                                   "(product=? OR product IS NULL) AND key NOT LIKE 'dpp:%'", (pn,)).fetchone()[0]
            cert = a["certificate"]
            item.update(kind="trade", agreement=a["agreement"], hs=a["hs"][0]["code"] if a["hs"] else None,
                        ready=blockers == 0, open_items=open_items,
                        period=f"{cert['valid_from']} to {cert['valid_to']}" if cert else None)
        elif pn in dpp_pns:
            d = analysis.dpp(con, pn)
            pending = sum(f["status"] in ("conflict", "gap") for f in d["fields"])
            item.update(kind="passport", ready=pending == 0, pending=pending, fields=len(d["fields"]))
        else:
            continue
        out.append(item)
    return out


def svg_bar(segs, total, width=420, height=22):
    """Stacked horizontal bar of material value by origin status; 2px surface gaps; rounded ends."""
    x, parts = 0.0, []
    usable = width - 2 * max(0, len(segs) - 1)
    for i, (k, v) in enumerate(segs):
        w = usable * v / total if total else 0
        parts.append({"x": round(x, 1), "w": round(max(w, 1), 1), "color": STATUS_COLOR[k], "ink": STATUS_TEXT[k],
                      "label": STATUS_LABEL[k], "value": v, "pct": round(100 * v / total) if total else 0})
        x += w + 2
    return {"parts": parts, "width": width, "height": height}
