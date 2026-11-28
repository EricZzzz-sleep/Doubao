"""Flags: plain-code checks that work on any manufacturer's facts. Every flag cites the facts behind it.

  blocker  must be resolved (or consciously accepted by a person) before a certificate/passport is issued
  warning  weakens the evidence or will become a problem soon
  info     worth knowing
"""
import json
import re
from collections import defaultdict

from . import analysis, config, db
from .lexicon import REGIONS, SUBSTITUTE, country_code, fold
from .profile import Profile


def _ev(*lists):
    ids = []
    for fl in lists:
        for f in (fl if isinstance(fl, list) else [fl]):
            if f and f.get("id") and f["id"] not in ids:
                ids.append(f["id"])
    return ids


def flag(con, key, rule, severity, product, subject, title, detail, recommendation, evidence):
    con.execute("""INSERT OR REPLACE INTO flags(key, rule, severity, product, subject, title, detail,
                   recommendation, evidence, status) VALUES (?,?,?,?,?,?,?,?,?,'open')""",
                (key, rule, severity, product, subject, title, detail, recommendation, json.dumps(evidence)))


def run(con, verbose=True):
    con.execute("DELETE FROM flags")
    prof = Profile(con)
    S = prof.short
    agr, area = analysis.agreement()
    as_of = config.AS_OF
    trade = analysis.trade_products(con)

    # ------------------------------------------------ per trade product
    for pn in trade:
        a = analysis.cusma_analysis(con, pn)
        cert = a["certificate"]
        for l in a["lines"]:
            o, item = l["origin"], l["input_pn"]
            claim_cc = {country_code(c["value"]) for c in o["claims"]} - {None}
            if o["status"] in ("unknown", "mixed") and claim_cc & area and not l["consumable"]:
                share = f"{100 * (l['ext_cost'] or 0) / a['material_total']:.0f} %" if a["material_total"] else "?"
                flag(con, f"origin-conflict:{item}", "origin_conflict", "blocker", pn, item,
                     f"{item}: our records say {'/'.join(sorted(claim_cc))}, the evidence does not support it",
                     f"{l['description']} from {S(l['supplier'])}, {share} of material cost. Records: "
                     f"{'; '.join(sorted({c['value'] for c in o['claims']}))}. Evidence: "
                     f"{'; '.join(sorted({e['value'] for e in o['evidence']})) or 'none'}.",
                     "Get a signed origin declaration from the actual manufacturer, or treat as non-originating.",
                     _ev(o["evidence"], o["claims"]))
            elif o["status"] == "unknown" and not l["consumable"] and (l["ext_cost"] or 0) > 0:
                flag(con, f"origin-unknown:{item}", "origin_unknown", "warning", pn, item,
                     f"{item}: no origin evidence on file", f"{l['description']} from {S(l['supplier'])}.",
                     "Ask the supplier for an origin declaration or certificate.", _ev(o["claims"]))
            if o["cert_valid_to"] and o["cert_valid_to"] < as_of:
                flag(con, f"cert-expired:{item}", "cert_expired", "blocker", pn, item,
                     f"{item}: supplier origin certification expired {o['cert_valid_to']}",
                     f"Origin of {l['description']} from {S(l['supplier'])} rests on a certificate that is no longer "
                     "valid for current shipments.", "Request the new certification before certifying our product.",
                     _ev(db.facts(con, item, "origin_certificate_valid_to")))
            elif o["cert_valid_to"] and cert and cert["valid_to"] and o["cert_valid_to"] < cert["valid_to"]:
                flag(con, f"cert-expiry:{item}:{pn}", "cert_expiry", "warning", pn, item,
                     f"{item}: supplier certification ends {o['cert_valid_to']}, ours runs to {cert['valid_to']}",
                     f"Our certificate covers shipments until {cert['valid_to']}; the supporting certification from "
                     f"{S(l['supplier'])} ends {o['cert_valid_to']}.",
                     "Request a renewal in time, or shorten our blanket period.",
                     _ev(db.facts(con, item, "origin_certificate_valid_to"), db.facts(con, cert["subject"], "valid_to")))
            for n in o["notes"]:
                m = re.match(r"Origin documents cover (\d+) of (\d+)", n)
                if m:
                    flag(con, f"coverage:{item}", "evidence_coverage", "warning", pn, item, f"{item}: {n.lower()}",
                         f"Origin is inferred from {m.group(1)} mill/lot document(s), but {m.group(2)} lots or heats "
                         "were received. Each can come from a different mill.",
                         "Ask the supplier for the missing mill test reports.",
                         _ev(o["evidence"], [f for u in o["units"] for f in db.facts(con, u["id"], "received")]))
        unknown = [l for l in a["lines"] if l["origin"]["status"] in ("unknown", "mixed") and not l["consumable"]]
        lo, hi = a["rvc_tv"]
        if unknown and lo is not None:
            flag(con, f"rvc-range:{pn}", "rvc_range", "info", pn, pn,
                 f"{pn}: regional value content {lo}–{hi} % (transaction value) depending on unknown inputs",
                 "Unknown: " + ", ".join(f"{l['input_pn']} {l['ext_cost'] or 0:.2f}" for l in unknown)
                 + f". Net cost method (approx.): {a['rvc_nc'][0]}–{a['rvc_nc'][1]} %.",
                 "Confirm the product-specific rule of origin with a customs broker.", [])
        for t in a["tariff_shift"]:
            for code, ok in t["shift"].items():
                if not ok:
                    flag(con, f"shift:{pn}:{t['input']}:{code}", "tariff_shift", "warning", pn, t["input"],
                         f"{t['input']} (HS {t['hs']}) is in the same heading as {pn} under {code}",
                         f"If {t['input']} is not originating, a heading-change test for {code} fails. Its origin is "
                         "decisive.", "Resolve this input's origin first.", _ev(db.facts(con, t["input"], "hs")))
        on_cert = db.facts(con, pn, "hs_on_certificate")
        stated = db.facts(con, pn, "hs_stated")
        codes = {f["value"] for f in on_cert + stated if f["value"] != "(blank)"}
        blank = on_cert and on_cert[0]["value"] == "(blank)"
        if blank or len(codes) > 1:
            flag(con, f"hs:{pn}", "hs_conflict", "blocker" if blank else "warning", pn, pn,
                 f"{pn}: HS classification {'missing on our certificate' if blank else 'differs between documents'}",
                 "Codes found: " + ", ".join(sorted(codes) or ["none"]) + ". Suggested: "
                 + ", ".join(h["code"] for h in a["hs"]) + ". " + (a["hs"][0]["why"] if a["hs"] else ""),
                 "Have a customs broker confirm one 6-digit code.", _ev(on_cert, stated))
        if not cert:
            flag(con, f"no-cert:{pn}", "no_certificate", "info", pn, pn,
                 f"{pn} is sold into the {agr} area but no origin certification was found",
                 f"Customer {S(a['product'].get('customer'))} ({a['product'].get('customer_country')}).",
                 "Prepare a certification once the evidence is complete.", [])

    # ------------------------------------------------ outgoing certificates
    for c in analysis.outgoing_certs(con).values():
        risks = db.facts(con, "SELF", "risk:blocker")
        if risks:
            flag(con, f"cert-process:{c['subject']}", "cert_process", "blocker", None, c["subject"],
                 f"{c['subject'][5:]} was prepared without an evidence file",
                 f"Certifier: {c['certifier']}. Internal message: \"{risks[0]['snippet']}\". The certifier is legally "
                 "responsible and must keep supporting records.",
                 "Re-issue once blockers are resolved; keep this evidence pack as the file.",
                 _ev(risks, db.facts(con, c["subject"], "certifier")))
    for sev in ("warning",):
        for f in db.facts(con, "SELF", f"risk:{sev}"):
            flag(con, f"risk:{f['id']}", "risk_statement", sev, None, "SELF", f["value"],
                 f"\"{f['snippet']}\"", "Check with a customs broker or the responsible person.", _ev(f))

    # ------------------------------------------------ BOM versions disagree / ERP not updated
    for r in con.execute("SELECT DISTINCT product FROM bom_lines").fetchall():
        pn = r["product"]
        srcs = analysis.bom_sources(con, pn)
        main = {b["input_pn"] for b in analysis.bom(con, pn, srcs[0])} if srcs else set()
        for other in srcs[1:]:
            items = {b["input_pn"] for b in analysis.bom(con, pn, other)}
            if items and items != main:
                flag(con, f"bom-diff:{pn}:{other}", "bom_mismatch", "warning", pn, pn,
                     f"{pn}: BOM versions disagree ({other.rsplit('/', 1)[-1]})",
                     f"Main BOM has {', '.join(sorted(main - items)) or '-'}; {other.rsplit('/', 1)[-1]} has "
                     f"{', '.join(sorted(items - main)) or '-'}.",
                     "Update the outdated BOM (often the ERP after an engineering change).",
                     _ev(db.facts(con, pn, "erp_bom_updated"), db.facts(con, pn, "bom_rev")))

    # ------------------------------------------------ substitutes received instead of BOM parts
    bom_items = {r["input_pn"] for r in con.execute("SELECT DISTINCT input_pn FROM bom_lines")}
    for f in db.facts(con, attribute="receiving_note") + db.facts(con, attribute="purchases_note"):
        if re.search(SUBSTITUTE, fold(f["value"])) and f["subject"] not in bom_items:
            sub = f["subject"]
            rec = db.facts(con, sub, "received")
            sup = (db.facts(con, sub, "received_from") or [{"value": None}])[0]["value"]
            nocert = db.facts(con, sup, "certifies_origin") if sup else []
            flag(con, f"substitute:{sub}", "substitute", "blocker", None, sub,
                 f"{sub}: substitute parts received instead of a BOM item",
                 f"\"{f['value']}\". {len(rec)} deliveries from {S(sup)}"
                 + (", which does not certify origin." if nocert else ".")
                 + " Parts actually shipped may not match the certified BOM part.",
                 "Check production travellers for which parts were used; declare or quarantine.",
                 _ev(f, rec, nocert))

    # ------------------------------------------------ suppliers
    asl = db.facts(con, "SUPPLIER_LIST", "approved")
    if asl:
        listed = set(asl[0]["value"].split("|"))
        for s in sorted({r["supplier"] for r in con.execute("SELECT DISTINCT supplier FROM bom_lines") if r["supplier"]}):
            if s not in listed and prof.role(s) == "supplier":
                flag(con, f"asl:{s}", "unapproved_supplier", "warning", None, s,
                     f"{S(s)} supplies BOM parts but is not on the approved supplier list",
                     "Purchasing procedures usually allow only listed suppliers for product parts.",
                     "Evaluate and approve the supplier, or re-source.", _ev(asl, db.facts(con, attribute="supplier")[:0]))
    for f in db.facts(con):
        if f["attribute"].startswith("cert:") and f["attribute"].endswith(":valid_to") and f["subject"] != "SELF":
            s, std = f["subject"], f["attribute"].split(":")[1]
            expired = f["value"] < as_of or db.facts(con, s, f"cert:{std}:status")
            claim = [c for c in db.facts(con, s, "cert_status_claim") if "valid" in fold(c["value"])]
            if expired and claim:
                flag(con, f"expired:{s}:{std}", "expired_cert", "warning", None, s,
                     f"{S(s)}: {std} expired {f['value']}, our records still say valid",
                     "The supplier list (and anything copied from it) is out of date.",
                     "Update the supplier list; do not cite this certificate.", _ev(f, claim))
            elif not expired and f["value"] < "9999" and f["value"][:4] <= str(int(as_of[:4]) + 1):
                flag(con, f"expiring:{s}:{std}", "expiring_cert", "info", None, s,
                     f"{S(s)}: {std} certificate expires {f['value']}", "", "Request the renewal certificate.", _ev(f))

    # ------------------------------------------------ marketing / self claims vs evidence
    all_lines = [l for pn in [r["product"] for r in con.execute("SELECT DISTINCT product FROM bom_lines")]
                 for l in analysis.bom(con, pn)]
    for f in db.facts(con, "SELF", "claim:supply_chain"):
        region = next((v for k, v in REGIONS.items() if k in fold(f["value"])), None) or {prof.self_country}
        outside = sorted({(l["input_pn"], c) for l in all_lines
                          for c in analysis.input_origin(con, l["input_pn"], l["uom"])["countries"] if c not in region})
        if outside:
            flag(con, f"claim:{f['value']}", "marketing_claim", "warning", None, "SELF",
                 f"\"{f['value']}\" is contradicted by origin evidence",
                 "Inputs from outside: " + ", ".join(f"{i} ({c})" for i, c in outside[:8]) + f". Source: {f['doc_id']}",
                 "Correct the wording in brochures and on the website.", _ev(f))
    for f in db.facts(con, "SELF", "claim:material_origin"):
        mat = "alumin" if "alumin" in f["value"] else "steel"
        region = next((v for k, v in REGIONS.items() if k in fold(f["value"])), None) or {prof.self_country}
        bad = [u for l in all_lines if mat in fold(l["description"])
               for u in analysis.input_origin(con, l["input_pn"], l["uom"])["units"]
               if u["country"] and country_code(u["country"]) not in region]
        if bad:
            flag(con, f"claim:{f['value']}", "marketing_claim", "warning", None, "SELF",
                 f"\"{f['value']}\" is not true for every lot",
                 "; ".join(f"lot {u['id'][4:]} produced in {u['country']}" + (f", {u['co2']} kg CO2e/kg" if u['co2'] else "")
                           for u in bad[:3]) + f". Source: {f['doc_id']}",
                 "Qualify the claim per lot or stop making it.", _ev(f, [u["fact"] for u in bad]))

    # ------------------------------------------------ internal records vs mill evidence (any product)
    for l in all_lines:
        o = analysis.input_origin(con, l["input_pn"], l["uom"])
        claim_cc = {country_code(c["value"]): c for c in o["claims"] if country_code(c["value"])}
        for cc, c in claim_cc.items():
            if o["countries"] and cc not in o["countries"] and o["status"] != "unknown":
                flag(con, f"record:{l['input_pn']}:{cc}", "record_conflict", "warning", l["product"], l["input_pn"],
                     f"{l['input_pn']}: a record says {c['value']}, evidence says {', '.join(o['countries'])}",
                     f"{c['doc_id'].rsplit('/', 1)[-1]} vs mill/supplier documents. A distributor's location is not "
                     "the country of origin.", "Correct the record.", _ev(c, o["evidence"]))

    # ------------------------------------------------ passports
    for pn in analysis.passport_products(con):
        for fld in analysis.dpp(con, pn)["fields"]:
            if fld["status"] in ("conflict", "gap"):
                flag(con, f"dpp:{pn}:{fld['key']}", "dpp_" + fld["status"],
                     "blocker" if fld["status"] == "conflict" else "warning", pn, f"DPP:{fld['key']}",
                     f"{pn} passport: {fld['en'].lower()} — " + ("draft disagrees with evidence" if fld["status"] ==
                                                                 "conflict" else "missing"),
                     fld["note"] or (f"Draft value: {fld['draft']}" if fld["draft"] else "No source document found."),
                     "Correct before sending to the customer.", _ev(fld["sources"], fld["draft_fact"]))

    # ------------------------------------------------ document hygiene
    taxes = defaultdict(set)
    for f in db.facts(con, attribute="tax_on_invoice"):
        taxes[f["subject"]].add((f["value"], f["id"], f["doc_id"]))
    for s, vals in taxes.items():
        if len({v for v, *_ in vals}) > 1:
            flag(con, f"tax:{s}", "invoice_anomaly", "info", None, s, f"{S(s)}: tax treatment differs between invoices",
                 "; ".join(f"{d.rsplit('/', 1)[-1]}: {v}" for v, _, d in sorted(vals)),
                 "Ask the supplier which is correct.", [i for _, i, _ in vals])
    for r in con.execute("SELECT id, doc_date FROM documents WHERE status='relevant' AND doc_date IS NOT NULL"):
        m = re.search(r"(20\d\d)", r["id"].rsplit("/", 1)[-1])
        if m and r["id"].endswith(".eml") and m.group(1) != r["doc_date"][:4]:
            flag(con, f"filename:{r['id']}", "filename_mismatch", "info", None, r["id"],
                 f"File name says {m.group(1)}, the email is dated {r['doc_date']}",
                 "Documents are classified by content, not file names.", "", [])

    db.apply_reviews(con)
    if verbose:
        rows = con.execute("SELECT severity, COUNT(*) n FROM flags GROUP BY severity").fetchall()
        print("rules:", ", ".join(f"{r['severity']}={r['n']}" for r in rows))
