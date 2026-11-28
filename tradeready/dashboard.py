"""Numbers for the home page and the buyer portal (no rendering here)."""
from collections import Counter

from . import analysis
from .profile import Profile


def admin_stats(con):
    prof = Profile(con)
    docs = Counter(r["status"] for r in con.execute("SELECT status FROM documents"))
    sev = Counter(r["severity"] for r in con.execute("SELECT severity FROM flags WHERE status='open'"))

    products = []
    for pn in analysis.trade_products(con):
        a = analysis.cusma_analysis(con, pn)
        blockers = [f for f in con.execute("SELECT key FROM flags WHERE status='open' AND severity='blocker' "
                                           "AND (product=? OR product IS NULL) AND key NOT LIKE 'dpp:%'", (pn,))]
        products.append({"pn": pn, "name": a["product"].get("name"), "customer": prof.short(a["product"].get("customer")),
                         "country": a["product"].get("customer_country"), "kind": "trade",
                         "blockers": len(blockers), "ready": not blockers})
    for pn in analysis.passport_products(con):
        d = analysis.dpp(con, pn)
        bad = [f for f in d["fields"] if f["status"] in ("conflict", "gap")]
        products.append({"pn": pn, "name": d["product"].get("name"), "customer": prof.short(d["product"].get("customer")),
                         "country": d["product"].get("customer_country"), "kind": "passport",
                         "blockers": len(bad), "ready": not bad})

    return {"company": prof.self_name, "docs": docs, "sev": sev, "products": products,
            "agreement": analysis.agreement()[0]}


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
