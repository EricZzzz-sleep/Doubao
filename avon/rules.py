"""Step 5: flags. Plain code, not the LLM, so every flag is explainable and repeatable.

Severity:
  blocker  must be resolved (or consciously accepted by a person) before a certificate/passport is issued
  warning  weakens the evidence or will become a problem soon
  info     worth knowing; not a compliance problem by itself
"""
import json
import re

from . import analysis, db
from .config import AS_OF, USMCA, country_code


def _ev(*facts_lists):
    ids = []
    for fl in facts_lists:
        for f in (fl if isinstance(fl, list) else [fl]):
            if f and f.get("id") and f["id"] not in ids:
                ids.append(f["id"])
    return ids


def flag(con, key, rule, severity, product, subject, title, detail, recommendation, evidence):
    con.execute("""INSERT OR REPLACE INTO flags(key, rule, severity, product, subject, title, detail,
                   recommendation, evidence, status) VALUES (?,?,?,?,?,?,?,?,?,'open')""",
                (key, rule, severity, product, subject, title, detail, recommendation, json.dumps(evidence)))


def cusma_products(con):
    pns = {f["value"] for f in db.facts(con, "CERT:APW-CUSMA-2026-01", "covers")}
    return sorted(pns)


def run(con, verbose=True):
    con.execute("DELETE FROM flags")
    cert = "CERT:APW-CUSMA-2026-01"
    blanket_to = (db.facts(con, cert, "blanket_to") or [{"value": None}])[0]

    for pn in cusma_products(con):
        a = analysis.cusma_analysis(con, pn)
        for l in a["lines"]:
            o, ipn = l["origin"], l["input_pn"]
            # 1. Conflicting origin statements
            claim_cc = {country_code(c["value"]) for c in o["claims"]} - {None}
            if o["status"] in ("unknown", "mixed") and claim_cc & USMCA and not ipn.startswith("CN-"):
                flag(con, f"origin-conflict:{ipn}", "origin_conflict", "blocker", pn, ipn,
                     f"{ipn}: documents claim {'/'.join(sorted(claim_cc))} origin, evidence does not support it",
                     f"{l['description']} ({l['supplier']}), CAD {l['ext_cost']:.2f} of CAD {a['material_total']:.2f} "
                     f"material. Internal records say {', '.join(sorted({c['value'] for c in o['claims']}))}; "
                     f"the evidence says {', '.join(sorted({e['value'] for e in o['evidence']})) or 'nothing'}.",
                     "Get a signed origin declaration from the actual manufacturer, or treat as non-originating.",
                     _ev(o["evidence"], o["claims"]))
            # 2. Supplier certification expires inside the customer blanket period
            if o["cert_valid_to"] and blanket_to["value"] and o["cert_valid_to"] < blanket_to["value"]:
                flag(con, f"cert-expiry:{ipn}:{pn}", "cert_expiry", "warning", pn, ipn,
                     f"{ipn}: supplier certification ends {o['cert_valid_to']}, our certificate runs to {blanket_to['value']}",
                     f"Avonbrook's blanket certificate to Brennick covers shipments until {blanket_to['value']}, "
                     f"but the supporting supplier certification for {ipn} ({l['supplier']}) ends {o['cert_valid_to']}.",
                     "Diary a renewal request for January, or shorten our blanket period.",
                     _ev(db.facts(con, ipn, "cusma_cert_valid_to"), blanket_to))
            # 3. Thin heat/lot coverage
            for n in o["notes"]:
                m = re.match(r"Origin documents cover (\d+) of (\d+)", n)
                if m and int(m.group(1)) < int(m.group(2)):
                    flag(con, f"coverage:{ipn}", "evidence_coverage", "warning", pn, ipn,
                         f"{ipn}: {n.lower()}",
                         f"Origin is inferred from {m.group(1)} mill document(s) but {m.group(2)} heats/lots were "
                         "received this year. Each heat can come from a different mill.",
                         "Ask the service centre for the missing mill test reports (they are usually on file).",
                         _ev(o["evidence"], [f for u in o["units"] for f in db.facts(con, u["id"], "received")]))
        # 4. Regional value content depends on unknowns
        lo, hi = a["rvc_tv"]
        unknown = [l for l in a["lines"] if l["origin"]["status"] in ("unknown", "mixed") and
                   not l["input_pn"].startswith("CN-")]
        if unknown:
            flag(con, f"rvc-range:{pn}", "rvc_range", "info", pn, pn,
                 f"{pn}: regional value content {lo}–{hi} % (transaction value), depending on unknown inputs",
                 "Unknown-origin inputs: " + ", ".join(f"{l['input_pn']} CAD {l['ext_cost']:.2f}" for l in unknown) +
                 f". Net-cost method (approx.): {a['rvc_nc'][0]}–{a['rvc_nc'][1]} %.",
                 "Confirm the product-specific rule of origin with the broker; resolve the unknown inputs.",
                 _ev([f for l in unknown for f in l["origin"]["evidence"]]))
        # 5. Tariff shift blocked by a same-heading input
        for t in a["tariff_shift"]:
            for code, ok in t["shift"].items():
                if not ok and not t["input"].startswith("CN-"):
                    flag(con, f"shift:{pn}:{t['input']}:{code}", "tariff_shift", "warning", pn, t["input"],
                         f"{t['input']} (HS {t['hs']}) is in the same heading as {pn} under {code}",
                         f"If {t['input']} is not originating, a heading-change test for {code} fails because the input "
                         "is classified in the same heading. Its origin is decisive.",
                         "Resolve this input's origin first.", _ev(db.facts(con, t["input"], "hs")))
        # 6. HS disagreement / blank on certificate
        hs_cert = db.facts(con, pn, "hs_on_certificate")
        hs_po = db.facts(con, pn, "hs_customer_po")
        codes = {f["value"] for f in hs_cert + hs_po}
        if (hs_cert and hs_cert[0]["value"] == "(blank)") or len(codes) > 1:
            blank = hs_cert and hs_cert[0]["value"] == "(blank)"
            flag(con, f"hs:{pn}", "hs_conflict", "blocker" if blank else "warning", pn, pn,
                 f"{pn}: HS classification {'missing on our certificate' if blank else 'differs between documents'}",
                 f"Certificate: {hs_cert[0]['value'] if hs_cert else '-'}; customer PO: "
                 f"{hs_po[0]['value'] if hs_po else '-'}; suggested: "
                 + ", ".join(h["code"] for h in a["hs"]) + ". " + a["hs"][0]["why"],
                 "Ask the customs broker to confirm one 6-digit code; the certificate needs it for every good.",
                 _ev(hs_cert, hs_po, db.facts(con, pn, "hs_internal_note")))

    # 7. Substitute parts received in place of certified ones
    for f in db.facts(con, attribute="receiving_note"):
        if re.search(r"late - kits from|substitut|equiv", f["value"], re.I):
            sub = f["subject"]
            rec = db.facts(con, sub, "received")
            flag(con, f"substitute:{sub}", "substitute", "blocker", "AMB-220", sub,
                 f"{sub}: substitute bolts from a distributor used in place of certified Kestwood bolts",
                 f"Receiving log: \"{f['value']}\". {len(rec)} deliveries of {sub} from Bayline, whose own declaration "
                 "says origin is 'various'. Bolts actually in shipped parts may not be the US-origin Kestwood ones.",
                 "Check production travellers for which bolts were used in Brennick shipments; quarantine or declare.",
                 _ev(f, rec, db.facts(con, "Bayline", "certifies_origin")))
    # 8. Avonbrook certificate process
    prep = db.facts(con, cert, "prepared_as")
    if prep:
        flag(con, "apw-cert-process", "cert_process", "blocker", "AMB-240", cert,
             "Certificate APW-CUSMA-2026-01 was signed without an evidence file",
             "Signed 2026-09-01 by the sales manager, who called it \"just a form\". The certifier takes legal "
             "responsibility for the origin claim and must keep supporting records.",
             "Withdraw or re-issue once blockers are resolved; keep this evidence pack as the supporting file.",
             _ev(prep, db.facts(con, cert, "certifier")))
    belief = db.facts(con, "Avonbrook", "tariff_belief")
    if belief:
        flag(con, "tariff-belief", "misunderstanding", "warning", None, "Avonbrook",
             "Internal belief: the CUSMA certificate makes the 50% tariffs go away",
             "CUSMA origin and metal-content (Section 232-type) duties are separate questions; Brennick already "
             "asked for melt/cast data in April for exactly that reason.",
             "Confirm with the customs broker before telling customers anything.", _ev(belief))
    # 9. Section 232 metal-content response errors
    for f in db.facts(con, attribute="s232_counted_as"):
        flag(con, f"s232:{f['subject']}", "s232_error", "warning", "AMB-240", f["subject"],
             f"{f['subject']}: rubber isolator counted as steel in the metal-content declaration",
             "The April 2026 response to Brennick put rubber-metal pads in the steel balance.",
             "Correct the declaration: split rubber and steel mass.", _ev(f))
    gus_s232 = [c for c in db.facts(con, "PC-GUS-G14", "origin") if c["extractor"] == "s232"]
    if gus_s232:
        flag(con, "s232:PC-GUS-G14", "s232_error", "warning", "AMB-240", "PC-GUS-G14",
             "Metal-content declaration told Brennick the gusset steel was melted in Canada",
             "Based on a packing slip stamp; the distributor says origin is unknown.",
             "Send Brennick a corrected declaration once the true origin is known.",
             _ev(gus_s232, db.facts(con, "PC-GUS-G14", "origin_marking")))
    # 10. ERP vs engineering BOM
    eng = {b["input_pn"] for b in analysis.bom(con, "AMB-220")}
    erp = {b["input_pn"] for b in analysis.bom(con, "AMB-220", "erp")}
    if erp and eng != erp:
        flag(con, "erp-bom:AMB-220", "bom_mismatch", "warning", "AMB-220", "AMB-220",
             "ERP BOM for AMB-220 still at Rev B (old bolt)",
             f"Engineering BOM Rev C uses {', '.join(sorted(eng - erp))}; ERP export of 2026-11-10 still lists "
             f"{', '.join(sorted(erp - eng))}. ECN-26-003 marked the ERP update as pending.",
             "Update the ERP; purchasing and costing still follow Rev B.",
             _ev(db.facts(con, "AMB-220", "erp_bom_rev"), db.facts(con, "AMB-220", "ecn_erp_status")))
    # 11. Unapproved suppliers
    asl = (db.facts(con, "ASL", "approved_suppliers") or [{"value": ""}])[0]
    used = {b["supplier"] for b in con.execute("SELECT DISTINCT supplier FROM bom_lines WHERE source='engineering'")}
    for s in sorted(used):
        if s and s not in asl["value"]:
            flag(con, f"asl:{s}", "unapproved_supplier", "warning", None, s,
                 f"{s} supplies BOM parts but is not on the Approved Supplier List",
                 f"QP-05 says only listed suppliers may be used for product-related purchases (ASL rev 2025-11).",
                 "Evaluate and approve the supplier, or re-source.", _ev(asl, db.facts(con, s, "supplier")))
    # 12. Stated ISO status vs certificate
    for s in ("Alumarel", "Valdora", "Kestwood"):
        to = db.facts(con, s, "iso9001_valid_to")
        claim = db.facts(con, s, "asl_iso_claim")
        if to and to[0]["value"] < AS_OF and claim and "valid" in str(claim[0]["value"]).lower():
            flag(con, f"iso:{s}", "expired_cert", "warning", None, s,
                 f"{s}: ISO 9001 certificate expired {to[0]['value']}, records still say valid",
                 "Approved Supplier List and the AMB-230 passport draft both call it valid.",
                 "Update the ASL; do not cite this certificate in the passport.", _ev(to, claim,
                                                                                     db.facts(con, s, "iso9001_status")))
        elif to and to[0]["value"] < (blanket_to["value"] or "9999"):
            flag(con, f"iso-soon:{s}", "expiring_cert", "info", None, s,
                 f"{s}: ISO 9001 certificate expires {to[0]['value']}", "Within the next 12 months.",
                 "Request the renewal certificate.", _ev(to))
    # 13. Marketing claims vs evidence
    claim = db.facts(con, "AMB Series", "supply_chain_claim")
    non_na = [l for pn in ("AMB-220", "AMB-230", "AMB-240", "AMB-250", "AMB-210")
              for l in analysis.bom(con, pn) if l["origin_claim"] and country_code(l["origin_claim"])
              and country_code(l["origin_claim"]) not in USMCA]
    if claim and non_na:
        flag(con, "claim:north-american", "marketing_claim", "warning", None, "AMB Series",
             "\"100% North American supply chain\" is contradicted by our own BOMs",
             "Non-North-American inputs: " + ", ".join(sorted({f"{l['input_pn']} ({l['origin_claim']})" for l in non_na})),
             "Change the product overview and website wording.",
             _ev(claim, [f for l in non_na for f in db.facts(con, l["input_pn"], "origin")[:1]]))
    alu_claim = db.facts(con, "AMB Series", "aluminium_claim")
    abroad = [f for f in db.facts(con, attribute="cast_country") if country_code(f["value"]) not in USMCA]
    if alu_claim and abroad:
        flag(con, "claim:quebec-aluminium", "marketing_claim", "warning", "AMB-230", "AMB Series",
             "\"Low-carbon Québec aluminium\" is not true for every lot",
             f"Lot {abroad[0]['subject'][4:]} was cast in {abroad[0]['value']} (0 % recycled, 8.6 kg CO2e/kg).",
             "Qualify the claim per lot or stop making it.", _ev(alu_claim, abroad))
    # 14. Kelsey's tracker vs mill report (AMB-250 stainless)
    for f in db.facts(con, "RM-SS-SH304", "origin", kind="claim"):
        if country_code(f["value"]) == "CA":
            heat = db.facts(con, "HEAT:2K4417", "melt_country")
            if heat and country_code(heat[0]["value"]) != "CA":
                flag(con, "origin:RM-SS-SH304", "origin_conflict", "warning", "AMB-250", "RM-SS-SH304",
                     "Stainless sheet recorded as Canadian; mill report says Korea",
                     "Service-centre 'domestic stock' is where it was bought, not where it was made.",
                     "Fix the origin tracker before AMB-250 is ever certified.", _ev(f, heat))
    # 15. DPP draft vs evidence
    d = analysis.dpp(con)
    for fld in d["fields"]:
        if fld["status"] in ("conflict", "gap"):
            flag(con, f"dpp:{fld['key']}", "dpp_" + fld["status"], "blocker" if fld["status"] == "conflict" else "warning",
                 "AMB-230", f"DPP:{fld['key']}", f"Passport: {fld['en'].lower()} — "
                 + ("draft disagrees with evidence" if fld["status"] == "conflict" else "missing"),
                 fld["note"] or f"Draft value: {fld['draft']}", "Correct before sending to Lindqvist & Haag.",
                 _ev(fld["sources"], fld["draft_fact"]))
    # 16. Minor document anomalies
    for f in db.facts(con, attribute="tax_charged"):
        flag(con, f"tax:{f['subject']}", "invoice_anomaly", "info", None, f["subject"],
             f"{f['subject']}: Québec sales taxes charged on an Ontario delivery",
             "Other Alumarel invoices charge 13 % HST.", "Ask Alumarel for a corrected invoice.", _ev(f))
    for r in con.execute("SELECT id, doc_date FROM documents WHERE status='relevant' AND doc_date IS NOT NULL"):
        m = re.search(r"(20\d\d)", r["id"].rsplit("/", 1)[-1])
        if m and r["id"].endswith(".eml") and m.group(1) != r["doc_date"][:4]:
            flag(con, f"filename:{r['id']}", "filename_mismatch", "info", None, r["id"],
                 f"File name says {m.group(1)}, the email is dated {r['doc_date']}",
                 "We classify by content, not file names.", "", [])

    db.apply_reviews(con)
    if verbose:
        rows = con.execute("SELECT severity, COUNT(*) n FROM flags GROUP BY severity").fetchall()
        print("rules:", ", ".join(f"{r['severity']}={r['n']}" for r in rows))
