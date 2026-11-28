# Doubao · Avonbrook trade evidence

**K-Dub Hacks 2026 · Track 2: Your Data, Working for You**

Avonbrook's customer Brennick asked for a CUSMA certificate, and sales replied "we'll have it this week."
This tool reads Avonbrook's whole messy data room (193 files: PDFs, scans, photos, spreadsheets, emails, in
English, French and Spanish) and builds the **evidence behind that certificate, part by part**. It catches what a
customs auditor would catch, then **reuses the same verified data** for an EU Digital Product Passport for the
AMB-230. Prove it once, reuse it twice.

> Avonbrook and everything in its data room are fictitious, created by FEWA Group for K-Dub Hacks 2026.

## What it does

| Step | What happens | Where |
|---|---|---|
| 1. Ingest | Text per page from every file; tesseract OCR for scans and photos (41 files) | `avon/ingest.py` |
| 2. Classify | Document type and language by **content, not filename**; junk, duplicates, superseded revisions and the **HR file marked DO NOT SHARE are excluded** | `avon/classify.py` |
| 3. Extract | ~460 typed facts, each with **file, page, snippet, confidence, method** | `avon/extract.py` |
| 4. Analyse | Origin per BOM input at **lot/heat level**, regional value content **as a range**, indicative tariff-shift test, HS suggestions with reasoning | `avon/analysis.py` |
| 5. Flag | 30+ explainable flags from plain-code rules (blocker / warning / info) | `avon/rules.py` |
| 6. Review | A person accepts, resolves or dismisses each flag and verifies facts; decisions survive rebuilds | web UI, `reviews.json` |
| 7. Outputs | Product origin tracker · draft CUSMA certificate (refuses to say "ready" with open blockers) · DPP page with QR, EN/FR, buyer vs internal view · JSON API · MCP server | `avon/web`, `avon/mcp_server.py` |

## What it catches (on the sponsor data)

- **AMB-240 gusset (38 % of material cost):** internal records, a packing-slip stamp and the metal-content declaration all
  say Canada. The distributor's own declaration says "various / unknown" and the carton's "MADE IN" label is torn
  off. → *blocker*. Its HS heading matches the finished part, so it also decides the tariff-shift test.
- **Substitute bolts:** "Kestwood late - kits from Bayline": 2,500 uncertified bolt kits went into production in place of the US-certified ones.
- **Certificate APW-CUSMA-2026-01:** HS code blank for AMB-240, signed by sales as "just a form", blanket period runs to Aug 2027 while every supplier certificate ends Dec 2026.
- **HS conflict:** customer PO 8431.39 vs invoices 7326.90; both shown with reasoning, a person decides.
- **AMB-230 passport:** aluminium lot 26-0611 was cast in the UAE (0 % recycled, 8.6 kg CO2e/kg) while the draft, website and product overview say "Québec"; mass typo 1.24 vs 1.42 kg; supplier ISO certificate expired; CSA W47.1 covers steel only.
- **Evidence coverage:** mill test reports exist for 1 of 5 plate heats and 1 of 4 tube heats.
- Plus: ERP BOM stuck at Rev B, two BOM suppliers not on the Approved Supplier List, AMB-250 stainless recorded as Canadian but melted in Korea, rubber pads counted as steel, Québec taxes on an Ontario invoice, misleading file names.

## Quick start

```bash
pip install -r requirements.txt
sudo apt install poppler-utils tesseract-ocr tesseract-ocr-fra   # macOS: brew install poppler tesseract tesseract-lang

# put the sponsor data room at data/Avonbrook/ (never commit it)
python -m avon.pipeline                 # ingest → classify → extract → flag (first run ~40 s for OCR, then cached)
uvicorn avon.web.app:app --reload       # http://localhost:8000
pytest -q                               # end-to-end checks on the real data
```

Optional:

```bash
python -m avon.crawl                    # snapshot the website into data/website/, then rebuild
python -m avon.mcp_server               # MCP server (stdio) for a buyer's or Avonbrook's agent
ANTHROPIC_API_KEY=... python -m avon.llm extract|classify|vision   # optional AI layer
```

Pages: `/` overview · `/product/AMB-240` origin tracker · `/flags` review queue · `/certificate` draft certificate ·
`/dpp/AMB-230` passport (`?lang=fr`, `?view=internal`) · `/documents` · `/docs` API.

## Design choices

- **The company stays in control.** Data stays in Avonbrook's folder plus one SQLite file. The API and MCP server are read-only. Sensitive files are never processed or served.
- **The demo never depends on a live model.** Parsers and rules are deterministic; the LLM layer (`avon/llm.py`) is optional and everything it produces starts as `ai_suggested`. Photo observations a vision model made are cached in `annotations/vision_observations.json` and are reviewable like any other fact.
- **Evidence vs claims.** Supplier certificates, mill reports and invoices are *evidence*; BOM columns, trackers, marketing copy and emails are *claims*. Claims never decide origin; they are tested against evidence.
- **Ranges, not verdicts.** Unknown inputs give a best/worst regional value content. No legal origin determination is made; HS codes are suggestions.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) (including the Payload CMS mapping), [docs/DEMO.md](docs/DEMO.md) and [docs/GAME_PLAN.md](docs/GAME_PLAN.md).
