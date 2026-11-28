"""Flags: plain-code checks that work on any manufacturer's facts. Every flag cites the facts behind it.

  blocker  must be resolved (or consciously accepted by a person) before a certificate/passport is issued
  warning  weakens the evidence or will become a problem soon
  info     worth knowing
"""
import json
import re
from collections import defaultdict
from datetime import datetime

from . import analysis, config, db
from .lexicon import COUNTRIES, REGIONS, SUBSTITUTE, country_code, fold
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

    # plain-language helpers: names instead of codes, country names, readable dates
    def part(code):
        r = con.execute("SELECT description FROM bom_lines WHERE input_pn=? AND description IS NOT NULL LIMIT 1",
                        (code,)).fetchone()
        return f"{r['description']} ({code})" if r and r["description"] else code

    def prod(pn):
        p = analysis.product(con, pn) or {}
        return p.get("name") or pn

    def place(cc):
        return COUNTRIES[cc][0].title().replace("Usa", "the US") if cc in COUNTRIES else cc

    def places(ccs):
        return " and ".join(place(c) for c in sorted(ccs)) or "unknown"

    def day(d):
        try:
            return datetime.strptime(str(d)[:10], "%Y-%m-%d").strftime("%B %-d, %Y")
        except ValueError:
            return str(d)

    def signer(text):
        t = re.sub(r"^\s*(exporter|producer|importer)[^.]*\.\s*", "", text or "", flags=re.I)
        return t.split(",")[0].strip() or "someone"

    def quote(text, around="", n=240):
        t = re.sub(r"^[>\s]+|\s*\n[>\s]*", " ", text or "").strip()
        if len(t) <= n:
            return t
        k = fold(t).find(fold(around)[:25]) if around else -1
        start = max(0, k - n // 3) if k > 0 else 0
        cut = t[start:start + n]
        if start:
            cut = "…" + cut.split(" ", 1)[-1]
        return cut.rsplit(" ", 1)[0] + "…"

    # ------------------------------------------------ per trade product
    for pn in trade:
        a = analysis.cusma_analysis(con, pn)
        cert = a["certificate"]
        for l in a["lines"]:
            o, item = l["origin"], l["input_pn"]
            who = S(l["supplier"]) if l["supplier"] else "the supplier"
            claim_cc = {country_code(c["value"]) for c in o["claims"]} - {None}
            if o["status"] in ("unknown", "mixed") and claim_cc & area and not l["consumable"]:
                share = f"{100 * (l['ext_cost'] or 0) / a['material_total']:.0f}%" if a["material_total"] else "a large share"
                flag(con, f"origin-conflict:{item}", "origin_conflict", "blocker", pn, item,
                     f"We can’t prove where the {l['description']} comes from",
                     f"Your own files say it is from {places(claim_cc & area)}, but {who} has not sent any document that "
                     f"proves it. This part is {share} of the material cost of the {prod(pn)}, so it decides whether "
                     "that product can ship duty-free.",
                     f"Ask {who} for a signed letter saying where this part was made. If they can’t give one, "
                     "we will count it as foreign.",
                     _ev(o["evidence"], o["claims"]))
            elif o["status"] == "unknown" and not l["consumable"] and (l["ext_cost"] or 0) > 0:
                flag(con, f"origin-unknown:{item}", "origin_unknown", "warning", pn, item,
                     f"Nobody has told us where the {l['description']} is made",
                     f"{who} has not sent anything that says which country this part comes from.",
                     f"Ask {who} where it was made.", _ev(o["claims"]))
            if o["cert_valid_to"] and o["cert_valid_to"] < as_of:
                flag(con, f"cert-expired:{item}", "cert_expired", "blocker", pn, item,
                     f"{who}’s proof for the {l['description']} has expired",
                     f"Their certificate of origin ended on {day(o['cert_valid_to'])}, so it no longer covers "
                     "what you ship today.", f"Ask {who} for a new one before you sign yours.",
                     _ev(db.facts(con, item, "origin_certificate_valid_to")))
            elif o["cert_valid_to"] and cert and cert["valid_to"] and o["cert_valid_to"] < cert["valid_to"]:
                flag(con, f"cert-expiry:{item}:{pn}", "cert_expiry", "warning", pn, item,
                     f"{who}’s proof for the {l['description']} runs out before yours does",
                     f"Your certificate promises shipments until {day(cert['valid_to'])}, but theirs stops on "
                     f"{day(o['cert_valid_to'])}.",
                     "Ask them for the renewal now, or end your certificate earlier.",
                     _ev(db.facts(con, item, "origin_certificate_valid_to"), db.facts(con, cert["subject"], "valid_to")))
            for n in o["notes"]:
                m = re.match(r"Origin documents cover (\d+) of (\d+)", n)
                if m:
                    flag(con, f"coverage:{item}", "evidence_coverage", "warning", pn, item,
                         f"Only {m.group(1)} of {m.group(2)} deliveries of {l['description']} have a mill certificate",
                         "Each delivery can come from a different steel mill, so the others are not proven.",
                         f"Ask {who} for the missing mill certificates.",
                         _ev(o["evidence"], [f for u in o["units"] for f in db.facts(con, u["id"], "received")]))
        unknown = [l for l in a["lines"] if l["origin"]["status"] in ("unknown", "mixed") and not l["consumable"]]
        lo, hi = a["rvc_tv"]
        if unknown and lo is not None:
            flag(con, f"rvc-range:{pn}", "rvc_range", "info", pn, pn,
                 f"{prod(pn)}: between {lo}% and {hi}% of its value is North American",
                 "The exact number depends on parts we can’t prove yet: "
                 + ", ".join(l["description"] or l["input_pn"] for l in unknown) + ".",
                 "Once the missing proof arrives this becomes one number. A customs broker confirms the rule.", [])
        for t in a["tariff_shift"]:
            for code, ok in t["shift"].items():
                if not ok:
                    flag(con, f"shift:{pn}:{t['input']}:{code}", "tariff_shift", "warning", pn, t["input"],
                         f"Where the {part(t['input'])} comes from decides whether the {prod(pn)} qualifies",
                         "It has the same customs category as the finished product. If it is foreign, one of the "
                         "tests for duty-free shipping fails.",
                         "Prove where this part comes from first.", _ev(db.facts(con, t["input"], "hs")))
        on_cert = db.facts(con, pn, "hs_on_certificate")
        stated = db.facts(con, pn, "hs_stated")
        codes = {f["value"] for f in on_cert + stated if f["value"] != "(blank)"}
        blank = on_cert and on_cert[0]["value"] == "(blank)"
        if blank or len(codes) > 1:
            guess = a["hs"][0]["code"] if a["hs"] else "none"
            flag(con, f"hs:{pn}", "hs_conflict", "blocker" if blank else "warning", pn, pn,
                 f"The customs code is {'blank on your certificate' if blank else 'different in different files'} "
                 f"for the {prod(pn)}",
                 "Every product needs one tariff code (HS code) on the certificate. "
                 f"Codes in your files: {', '.join(sorted(codes)) or 'none'}. Our best guess: {guess}.",
                 "Ask a customs broker to confirm the right code.", _ev(on_cert, stated))
        if not cert:
            flag(con, f"no-cert:{pn}", "no_certificate", "info", pn, pn,
                 f"The {prod(pn)} has no certificate of origin yet",
                 f"{S(a['product'].get('customer'))} can only import it duty-free with one.",
                 "We can prepare it on the Export page once the missing proof is in.", [])

    # ------------------------------------------------ outgoing certificates
    for c in analysis.outgoing_certs(con).values():
        risks = db.facts(con, "SELF", "risk:blocker")
        if risks:
            flag(con, f"cert-process:{c['subject']}", "cert_process", "blocker", None, c["subject"],
                 f"Your certificate for {S(c.get('importer')) if c.get('importer') else 'your customer'} was signed "
                 "without the proof behind it",
                 f"It was signed by {signer(c['certifier'])}, but an internal message says: “{quote(risks[0]['snippet'], risks[0]['value'])}”. "
                 "Whoever signs is legally responsible and must keep the records.",
                 "Fix the other items on this list, then sign a new certificate from the Export page.",
                 _ev(risks, db.facts(con, c["subject"], "certifier")))
    seen_quotes = {quote(r["snippet"], r["value"]) for r in db.facts(con, "SELF", "risk:blocker")}
    for f in db.facts(con, "SELF", "risk:warning"):
        q = quote(f["snippet"], f["value"])
        if q in seen_quotes:
            continue
        seen_quotes.add(q)
        flag(con, f"risk:{f['id']}", "risk_statement", "warning", None, "SELF",
             f["value"], f"Found in an internal message: “{q}”",
             "Check it with whoever is responsible, or with a customs broker.", _ev(f))

    # ------------------------------------------------ parts lists disagree
    for r in con.execute("SELECT DISTINCT product FROM bom_lines").fetchall():
        pn = r["product"]
        srcs = analysis.bom_sources(con, pn)
        main = {b["input_pn"] for b in analysis.bom(con, pn, srcs[0])} if srcs else set()
        for other in srcs[1:]:
            items = {b["input_pn"] for b in analysis.bom(con, pn, other)}
            if items and items != main:
                flag(con, f"bom-diff:{pn}:{other}", "bom_mismatch", "warning", pn, pn,
                     f"Two parts lists for the {prod(pn)} don’t match",
                     f"The main list has {', '.join(part(x) for x in sorted(main - items)) or 'nothing extra'}; "
                     f"{other.rsplit('/', 1)[-1]} has {', '.join(part(x) for x in sorted(items - main)) or 'nothing extra'}. "
                     "Usually an old system wasn’t updated after a design change.",
                     "Update the old parts list.",
                     _ev(db.facts(con, pn, "erp_bom_updated"), db.facts(con, pn, "bom_rev")))

    # ------------------------------------------------ replacement parts used instead of approved ones
    bom_items = {r["input_pn"] for r in con.execute("SELECT DISTINCT input_pn FROM bom_lines")}
    for f in db.facts(con, attribute="receiving_note") + db.facts(con, attribute="purchases_note"):
        if re.search(SUBSTITUTE, fold(f["value"])) and f["subject"] not in bom_items:
            sub = f["subject"]
            rec = db.facts(con, sub, "received")
            sup = (db.facts(con, sub, "received_from") or [{"value": None}])[0]["value"]
            nocert = db.facts(con, sup, "certifies_origin") if sup else []
            flag(con, f"substitute:{sub}", "substitute", "blocker", None, sub,
                 f"Replacement parts ({sub}) were used instead of the approved ones",
                 f"Your receiving notes say: “{f['value']}”. {len(rec)} deliveries came from {S(sup) or 'a supplier'}"
                 + (", who gives no proof of origin." if nocert else ".")
                 + " The parts you shipped may not be the ones on your certificate.",
                 "Check which parts went into finished products, then fix the certificate or set the parts aside.",
                 _ev(f, rec, nocert))

    # ------------------------------------------------ suppliers
    asl = db.facts(con, "SUPPLIER_LIST", "approved")
    if asl:
        listed = set(asl[0]["value"].split("|"))
        for s in sorted({r["supplier"] for r in con.execute("SELECT DISTINCT supplier FROM bom_lines") if r["supplier"]}):
            if s not in listed and prof.role(s) == "supplier":
                flag(con, f"asl:{s}", "unapproved_supplier", "warning", None, s,
                     f"{S(s)} isn’t on your approved supplier list",
                     "They supply parts for your products, but your purchasing rules only allow approved suppliers.",
                     "Approve them, or buy from an approved supplier.", _ev(asl))
    for f in db.facts(con):
        if f["attribute"].startswith("cert:") and f["attribute"].endswith(":valid_to") and f["subject"] != "SELF":
            s, std = f["subject"], f["attribute"].split(":")[1]
            expired = f["value"] < as_of or db.facts(con, s, f"cert:{std}:status")
            claim = [c for c in db.facts(con, s, "cert_status_claim") if "valid" in fold(c["value"])]
            if expired and claim:
                flag(con, f"expired:{s}:{std}", "expired_cert", "warning", None, s,
                     f"{S(s)}’s {std} certificate has expired, but your list says it’s valid",
                     f"It ended on {day(f['value'])}. Your supplier list is out of date.",
                     "Update the list and don’t quote this certificate to customers.", _ev(f, claim))
            elif not expired and f["value"] < "9999" and f["value"][:4] <= str(int(as_of[:4]) + 1):
                flag(con, f"expiring:{s}:{std}", "expiring_cert", "info", None, s,
                     f"{S(s)}’s {std} certificate expires on {day(f['value'])}", "",
                     "Ask them for the renewed certificate.", _ev(f))

    # ------------------------------------------------ website / brochure claims vs the documents
    all_lines = [l for pn in [r["product"] for r in con.execute("SELECT DISTINCT product FROM bom_lines")]
                 for l in analysis.bom(con, pn)]
    for f in db.facts(con, "SELF", "claim:supply_chain"):
        region = next((v for k, v in REGIONS.items() if k in fold(f["value"])), None) or {prof.self_country}
        outside = sorted({(l["input_pn"], c) for l in all_lines
                          for c in analysis.input_origin(con, l["input_pn"], l["uom"])["countries"] if c not in region})
        if outside:
            flag(con, f"claim:{f['value']}", "marketing_claim", "warning", None, "SELF",
                 f"Your claim “{f['value']}” isn’t true",
                 "Some parts come from elsewhere: "
                 + ", ".join(f"{part(i)} from {place(c)}" for i, c in outside[:6]) + ".",
                 "Change the wording on your website and brochures.", _ev(f))
    for f in db.facts(con, "SELF", "claim:material_origin"):
        mat = "alumin" if "alumin" in f["value"] else "steel"
        region = next((v for k, v in REGIONS.items() if k in fold(f["value"])), None) or {prof.self_country}
        bad = [u for l in all_lines if mat in fold(l["description"])
               for u in analysis.input_origin(con, l["input_pn"], l["uom"])["units"]
               if u["country"] and country_code(u["country"]) not in region]
        if bad:
            flag(con, f"claim:{f['value']}", "marketing_claim", "warning", None, "SELF",
                 f"Your claim “{f['value']}” isn’t true for every delivery",
                 "; ".join(f"batch {u['id'][4:]} was made in {place(country_code(u['country']) or u['country'])}"
                           for u in bad[:3]) + ".",
                 "Change the claim, or say which batches it applies to.", _ev(f, [u["fact"] for u in bad]))

    # ------------------------------------------------ our own records vs supplier documents
    for l in all_lines:
        o = analysis.input_origin(con, l["input_pn"], l["uom"])
        claim_cc = {country_code(c["value"]): c for c in o["claims"] if country_code(c["value"])}
        for cc, c in claim_cc.items():
            if o["countries"] and cc not in o["countries"] and o["status"] != "unknown":
                fn = c["doc_id"].rsplit("/", 1)[-1]
                flag(con, f"record:{l['input_pn']}:{cc}", "record_conflict", "warning", l["product"], l["input_pn"],
                     f"One of your files has the wrong country for the {l['description']}",
                     f"{fn} says {place(cc)}, but the supplier’s documents say {places(o['countries'])}. "
                     "Where a supplier is located isn’t always where the part was made.",
                     f"Correct {fn}.", _ev(c, o["evidence"]))

    # ------------------------------------------------ product passports
    for pn in analysis.passport_products(con):
        for fld in analysis.dpp(con, pn)["fields"]:
            if fld["status"] in ("conflict", "gap"):
                wrong = fld["status"] == "conflict"
                flag(con, f"dpp:{pn}:{fld['key']}", "dpp_" + fld["status"], "blocker" if wrong else "warning",
                     pn, f"DPP:{fld['key']}",
                     f"Passport for the {prod(pn)}: “{fld['en']}” is {'wrong' if wrong else 'missing'}",
                     fld["note"] or (f"The draft says “{fld['draft']}”, but the documents don’t back that up."
                                     if fld["draft"] else "No document shows this yet."),
                     "Fix it before sending the passport to your customer." if wrong
                     else "Find the document that shows it, or leave it out.",
                     _ev(fld["sources"], fld["draft_fact"]))

    # ------------------------------------------------ paperwork details
    taxes = defaultdict(set)
    for f in db.facts(con, attribute="tax_on_invoice"):
        taxes[f["subject"]].add((f["value"], f["id"], f["doc_id"]))
    for s, vals in taxes.items():
        if len({v for v, *_ in vals}) > 1:
            flag(con, f"tax:{s}", "invoice_anomaly", "info", None, s, f"{S(s)} charges tax differently on different invoices",
                 "; ".join(f"{d.rsplit('/', 1)[-1]}: {v}" for v, _, d in sorted(vals)),
                 "Ask them which is right.", [i for _, i, _ in vals])
    for r in con.execute("SELECT id, doc_date FROM documents WHERE status='relevant' AND doc_date IS NOT NULL"):
        m = re.search(r"(20\d\d)", r["id"].rsplit("/", 1)[-1])
        if m and r["id"].endswith(".eml") and m.group(1) != r["doc_date"][:4]:
            flag(con, f"filename:{r['id']}", "filename_mismatch", "info", None, r["id"],
                 "An email’s file name has the wrong year",
                 f"The name says {m.group(1)} but it was sent on {day(r['doc_date'])}. We read the content, so the "
                 "results are not affected.", "", [])

    db.apply_reviews(con)
    if verbose:
        rows = con.execute("SELECT severity, COUNT(*) n FROM flags GROUP BY severity").fetchall()
        print("rules:", ", ".join(f"{r['severity']}={r['n']}" for r in rows))
