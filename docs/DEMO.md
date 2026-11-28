# 3-minute demo script

Setup: `python -m avon.pipeline && uvicorn avon.web.app:app`. For the QR code to work from a phone, run with
`AVON_PUBLIC_URL=http://<laptop-ip>:8000 uvicorn avon.web.app:app --host 0.0.0.0`.
Delete `reviews.json` before the demo so every flag starts open.

1. **The ask (20 s).** Open `/documents` and search for `Brennick_CUSMA_cert_request`. Brennick wants a certificate; sales says "this week."
2. **The mess (20 s).** Overview page: 193 files, 41 read by OCR, three languages, junk and the HR file excluded. Run `python -m avon.pipeline` live: it takes under a second once cached.
3. **The evidence (40 s).** `/product/AMB-240`: every input with its evidence and, separately, what people *said*. Click a source link to land on the page of the original file.
4. **The catch (40 s).** The gusset row: five records say Canada, the distributor says unknown, and the carton photo has a torn label. The regional value content is a range, 76–89 %, and the tariff-shift table shows the gusset is in the same heading as the bracket.
5. **Human in charge (20 s).** `/certificate` is red: NOT READY. In the review queue, type your name and "Requested Bayline mill declaration" on the gusset flag. The decision is logged and survives a rebuild.
6. **Reuse it twice (30 s).** Scan the QR code on `/dpp/AMB-230`. The buyer view hides fields in conflict; switch to the internal view and French. Lot 26-0611 shows UAE cast, 0 % recycled and 8.6 kg CO2e/kg, while the draft said Québec and 30 %.
7. **Close (10 s).** The data stays in Avonbrook's folder. Show the MCP tools (`certificate_readiness`, `get_part_origin`) that a buyer's agent can call.
