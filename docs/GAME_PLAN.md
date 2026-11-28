# Track 2 game plan: Avonbrook trade-ready data (48 h)

## The one-line pitch

Brennick asked Avonbrook for a CUSMA certificate, and sales said "we'll have it this week." Our tool reads the whole messy data room and builds the evidence behind that certificate part by part. It catches the problems a customs auditor would catch, and the same verified data then powers an EU Digital Product Passport for the AMB-230. Prove it once, reuse it twice.

## Scope (decided: go deep, not wide)

- **CUSMA tracker (core):** AMB-220 and AMB-240. Both go to Brennick (US) and both are on the existing certificate APW-CUSMA-2026-01. The AMB-240 holds most of the traps.
- **Digital Product Passport (bonus):** AMB-230. It goes to Lindqvist & Haag in Germany, and a half-filled DPP draft is already in `05_Trade/EU_DPP`. It reuses the same Alumarel evidence.
- **Out of scope:** AMB-210, AMB-250, ISO 9001 (that's Track B), and pretty UI.
- **Sponsor rules to honour:** no legal ruling on whether a product qualifies. Show the evidence and be honest about gaps. HS codes are *suggested* for a person to confirm. Every value links to its source file and page. A person approves before anything is used. Data stays in storage the company controls.

## Architecture (keep it boring and working)

1. **Company-controlled store:** the data-room folder as-is, plus a SQLite file next to it. Nothing leaves except LLM calls, so run a local-model option if you have time.
2. **Ingest:** pdftotext, python-docx, openpyxl and email parsing for native files. Tesseract or a vision model for the scans and photos. All files to text takes under a minute (`scripts/extract_text.py`).
3. **Classify:** an LLM labels each file's type (invoice, PO, mill cert, supplier origin cert, supplier declaration, BOM, spec, drawing, email, junk), language, supplier and part numbers. **Exclude junk and sensitive files** (for example `HR_export_contacts_DO_NOT_SHARE.xlsx`, the fantasy hockey pool). That's a "company in control" talking point.
4. **Extract into typed collections:** every field stores `value`, `source_file`, `page`, `confidence`, `verified`. Same schema for EN, FR and ES documents.
5. **Evidence graph:** each BOM line links to its supplier, lot or heat number, origin claims, origin evidence and validity dates.
6. **Rules engine (plain code, not the LLM):** conflict and gap flags (list below), cert expiry against the blanket period, a regional value content estimate with a best and worst case for unknown inputs, and HS suggestions with reasoning.
7. **Review UI:** a table of flags with approve, reject or override, each linking to the source page.
8. **Outputs:** (a) CUSMA tracker plus a *draft* certification showing the 9 minimum data elements and blockers, (b) a DPP web page plus QR code in EN and FR, (c) optional: a small MCP server or REST API a buyer's agent can query (`get_part_origin`, `get_evidence`, `list_open_flags`).
9. **README bonus:** one diagram showing how the collections map onto Payload CMS.

## Traps already found (our demo ammunition)

### AMB-240 / Brennick CUSMA

- **Gusset PC-GUS-G14 (Bayline), CAD 28 of the CAD 72.82 material cost, about 38%.** The BOM says origin "Unknown." Bayline's May 2026 declaration says it's a distributor and origin is "various / unknown." The carton photo has a torn "MADE IN" label and an Asian-language sticker. The "MADE IN CANADA" on the Jan packing slip looks like a receiving stamp. Yet the Section 232 response told Brennick the gusset was Canadian. Files: `Bayline_Supplier_Declaration_May2026.pdf`, `gusset_carton_label.jpg`, `Bayline_packing_slip_Jan2026_scan.pdf`, `Section232_Response_Brennick_Apr2026.xlsx`.
- **Taiwan inputs:** clevis kits and isolator pads from Jorvantek, CAD 26.20 per unit. This contradicts the product overview's "100% North American supply chain" claim.
- **Rough math to show, not to rule on:** non-originating or unknown material ≈ CAD 54.20 against a price of CAD 238. Show the regional value content as a range, with the gusset as the swing input.
- **Certificate APW-CUSMA-2026-01 problems:** the AMB-240 HS field is blank. It was signed by the sales manager, who emailed "it's just a form." The blanket period runs to 2027-08-31, but the Kestwood and Valdora supplier certificates expire 2026-12-31. Brennick asked for "all parts."
- **HS conflict:** Brennick's PO uses 8431.39, invoices and the cert use 7326.90, and `Wen_HS_notes.docx` asks "which is right??" The AMB-240 is a mix of steel, aluminium and rubber, so essential character is a question. Suggest it with reasoning and leave the decision to a person.
- **Section 232 response errors:** rubber isolator pads were counted as steel, and the gusset was called Canadian.
- **Tariff misunderstanding:** Marcus says the CUSMA cert makes them "exempt from the new 50% tariffs"; Raj questioned it. Metal-content tariffs and CUSMA origin are separate questions. Flag it and ask a mentor how to word it.

### AMB-220

- **ECN-26-003 changed the bolt to Kestwood HW-M12-BOLT, but the ERP BOM export (run 2026-11-10) still shows HW-M12-BOLT-OLD at Rev B.** Use the engineering BOM as the source of truth and flag the ERP.
- **Bayline "M12 bolt kit equiv.":** 2,500 sets bought in Mar, Jun and Sep 2026, origin "Various." A possible substitute for the certified Kestwood bolts on the line.
- Valdora bushings are the biggest cost (CAD 39.20). The Mexican cert is fine for 2026 but expires 2026-12-31. Valdora's ISO 9001 certificate expires 2026-12-15.

### AMB-230 DPP (Lindqvist & Haag)

- **Alumarel lot 26-0611 (mill cert CU-26-0611):** the billet was cast in the UAE with 0% recycled content. The DPP draft says "Origin: Québec" and "30% recycled," and the website says Québec aluminium for all aluminium variants.
- **Stale source:** Paul translated the 2025 fiche technique. The 2026-05 revision says typical environmental values don't apply to imported-billet lots and must be declared per lot.
- **Expired certificate:** the DPP lists "Alumarel ISO 9001 (valid)", but the certificate expired 2026-06-30 (`Lettre_renouvellement_ISO_reporte.pdf`, in French).
- **Mass typo:** the DPP says 1.24 kg, while the drawing and spec sheet say 1.42 kg.
- The lot reference is still TBD, so we can't tell which aluminium lot went into which parts. That's a traceability gap to flag.

### Other inconsistencies (show these as "we noticed")

- AMB-250 stainless: Kelsey's tracker says Canada, but MTR heat 2K4417 says melted in Korea. Service-centre stock is not origin.
- Invoice FA-26-0418 charged Québec taxes (TPS/TVQ) on an Ontario delivery; the others used HST.
- The website claims CMM inspection, but the equipment list says the CMM is "not calibrated."
- `Meg_tariff_worries_Jan2027.eml` is dated Aug 2026. Filenames lie, so classify by content.
- The EDI 810 resend error is harmless: the original was delivered. Good example of the tool *not* over-flagging.
- Duplicates and revisions (fiche technique 2025 vs 2026-05, drawing AMB-220 Rev B vs C, packing-slip scans): pick a winner and keep the history.

## 48-hour timeline

*Times are Toronto time. Confirm the submission deadline with the organizers. Sponsor mentors are on site only Friday evening and Saturday, so use them early.*

### Fri night (now to ~1 am): foundations

- [ ] Repo, stack and roles agreed (30 min max)
- [ ] Ingest all files to text, with OCR on scans
- [ ] File classifier run, manifest table with type, supplier, parts and junk flag
- [ ] Typed schema with provenance fields finalised
- [ ] **Ask mentors tonight:** HS for the mixed AMB-240, how to phrase the tariff point, and whether to present the regional content estimate as a range

### Sat morning (9 am to 1 pm): evidence graph

- [ ] Extraction for the ~60 relevant files (BOMs, costing, the six suppliers' documents, trade folder, Brennick emails, AMB-230 specs)
- [ ] BOM line to evidence linking for AMB-220, AMB-240 and AMB-230
- [ ] Rules engine v1: expiry, origin conflict, claim vs evidence, BOM vs ERP, mass and value checks

### Sat afternoon (1 to 6 pm): CUSMA output plus review loop

- [ ] Review UI: flag list, source preview, approve or override
- [ ] CUSMA tracker view plus regional value content range plus HS suggestions
- [ ] Draft certification with blockers listed (it should refuse to say "ready" while blockers are open)
- [ ] Second mentor check-in: show the flags and ask what we missed

### Sat evening (6 pm to midnight): reuse it twice

- [ ] DPP page for AMB-230 from the same evidence, plus QR, EN and FR
- [ ] Optional: MCP server or API with 3 tools
- [ ] End-to-end run from a clean database

### Sun morning: freeze and polish

- [ ] **Feature freeze 10 am**
- [ ] README: architecture diagram, Payload mapping, list of traps caught, honest limits
- [ ] Demo script rehearsed twice, backup screen recording made
- [ ] Submit with a buffer before the deadline

## Roles (merge if you're fewer than four)

- **Ingest/OCR:** parsing, OCR, classifier, manifest
- **Extraction/schema:** LLM extraction, provenance, evidence graph
- **Rules/compliance:** flags, regional content math, HS reasoning, cert draft, DPP fields. Owns the trap list.
- **App/demo:** review UI, DPP page and QR, API or MCP, demo script and README

## 3-minute demo script

1. **The ask (20 s):** Brennick's email and Marcus's "we'll have it this week."
2. **The mess (20 s):** 191 files, three languages, scans. Hit run.
3. **The evidence (40 s):** the AMB-240 breakdown, each value linked to its source page.
4. **The catch (40 s):** the gusset. The packing slip says Canada, the distributor says unknown, the carton photo says otherwise. The regional content range shifts. Then the expired supplier certs vs the blanket period.
5. **Human in charge (20 s):** a reviewer marks the gusset "needs supplier declaration" and the cert draft stays blocked.
6. **Reuse it twice (30 s):** scan the AMB-230 QR code. The passport flags the UAE billet lot and the expired ISO certificate, in EN and FR.
7. **Close (10 s):** the data stays in Avonbrook's folder, with an API for buyers' agents.

## Risks and cuts

- **OCR eats time:** only OCR the ~10 scans that matter (Bayline slip, gusset label, AMB-240 BOM printout, MTRs, Alumarel scan) and hand-verify them.
- **LLM extraction is flaky:** cache results and keep a manual-override JSON. The demo must not depend on a live model call.
- **If behind Saturday 6 pm:** cut the MCP server first, then FR output, then DPP polish. Never cut the provenance links or the review step.
