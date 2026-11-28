# 3-minute demo script

Setup (once):
```bash
python -m tradeready.pipeline --data data/Avonbrook --ai          # AI answers cached after the first run
python examples/make_lakeshore.py && python -m tradeready.pipeline --data examples/lakeshore_fabrication --ai
TR_DATA=data/Avonbrook TR_PUBLIC_URL=http://<laptop-ip>:8000 uvicorn tradeready.web.app:app --host 0.0.0.0
```
Delete `out/*.reviews.json` before the demo so every flag starts open.

1. **The problem (15 s).** 38 % of Canadian exports to the U.S. used CUSMA; the paperwork is the barrier. Brennick asks Avonbrook for a certificate and sales replies "this week."
2. **The kitchen sink (20 s).** Sign in as admin → `/overview`: 193 files, 41 read by OCR, EN/FR/ES, the company, 13 suppliers and the customers all learned from the folder, junk and the HR file excluded. The AI crawler summarized 164 documents and kept only quoted facts.
3. **Evidence vs claims (30 s).** `/product/AMB-240`: each input with what suppliers *proved* next to what we *said*, linked to the page of the original file.
4. **The catch (30 s).** The gusset: five internal records say Canada, the distributor says unknown, the carton label is torn. RVC is a range of 76–89 %, and the gusset decides the tariff-shift test. Open it in the review queue and click **Explain & draft email**: plain-language explanation plus a ready-to-send request to the distributor.
5. **Human in charge (15 s).** `/certificate` is red: NOT READY. Resolve or accept a finding with your name; it survives rebuilds.
6. **Reuse it twice (30 s).** Scan the QR code on `/dpp/AMB-230`: the buyer view hides fields in conflict; switch to the internal view and French. Lot 26-0611 shows UAE, 0 %, 8.6 kg CO2e/kg vs the draft's "Québec, 30 %". Ask: *"Where was the aluminium in AMB-230 cast?"* → every lot, with citations.
7. **Universal (20 s).** Restart with `TR_DATA=examples/lakeshore_fabrication`: a different company, file names, French headers, a Spanish certificate. Same code, its own problems found: distributor hinges, expired T-MEC certificate, India-melted "100% Canadian steel".
8. **Front door (10 s).** MCP tools (`certificate_readiness`, `get_part_origin`, `ask`) for a buyer's agent; the data never leaves the company's folder.
