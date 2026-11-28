# TradeReady · from a paperwork mountain to trade-ready evidence

**K-Dub Hacks 2026 · Track 2: Your Data, Working for You**

Only 38 % of U.S. imports from Canada went in under CUSMA in 2024, even though the duty-free list covered about
94 % of Canadian exports (RBC Economics, 2025). Small manufacturers skip the rules-of-origin paperwork because the
evidence is buried in invoices, mill certificates, emails and spreadsheets, in two or three languages.

**TradeReady turns any small manufacturer's folder into trade-ready evidence.** Point it at a folder of
everything (plus the company website), and it works out who the company is, who its suppliers and customers are,
what each file is, and what it proves, then shows what's missing before anyone signs a certificate or sends an
EU Digital Product Passport.

It is **not tied to one company**. The same code runs on the sponsor's Avonbrook data room and on
`examples/lakeshore_fabrication`, a second invented manufacturer with different file names, column headers in
English and French, a Spanish supplier certificate and different problems. Both are covered by the tests.

```
 1 kitchen sink          2 crawlers (rules + AI)       3 typed facts               4 collections          5 front door
 folder + website  ──►   read · OCR · classify   ──►   value + file + page   ──►   products · BOMs   ──►  web UI · JSON API
 any names, EN/FR/ES     who wrote it? what is it?     + quote + confidence        lots · certificates    MCP server · Ask AI
                                                       evidence vs claim           flags (human review)
```

## Quick start (any company)

```bash
pip install -r requirements.txt
sudo apt install poppler-utils tesseract-ocr tesseract-ocr-fra tesseract-ocr-spa   # macOS: brew install poppler tesseract tesseract-lang

python -m tradeready.pipeline --data /path/to/company-folder     # rules only, offline, ~seconds (OCR cached)
python -m tradeready.pipeline --data /path/to/company-folder --ai  # + generative AI crawler (needs .env)
TR_DATA=/path/to/company-folder uvicorn tradeready.web.app:app      # http://localhost:8000
```

Try it without any sponsor data:

```bash
python examples/make_lakeshore.py
python -m tradeready.pipeline --data examples/lakeshore_fabrication
TR_DATA=examples/lakeshore_fabrication uvicorn tradeready.web.app:app
pytest -q
```

Optional per-company settings in `<folder>/tradeready.json`:
`{"company": "...", "country": "CA", "currency": "CAD", "agreement": "CUSMA", "as_of": "2026-11-28", "exclude_patterns": [...]}`.
Nothing is required: the company, country and currency are inferred from letterheads.

### Generative AI (optional)

Any OpenAI-compatible endpoint. Create `.env` (git-ignored, never commit keys):

```
TR_LLM_BASE_URL=https://your-endpoint/v1
TR_LLM_API_KEY=sk-...
TR_LLM_MODEL=model-name
```

- **AI crawler** (`--ai`): reads every relevant document in any language, writes an English summary and proposes facts. **A fact is kept only if its quote is literally found in the document**; everything starts as "AI-suggested" until a person verifies it.
- **Explain & draft email**: on any flag, a plain-language explanation and a ready-to-edit email asking the supplier or customer for exactly the missing evidence.
- **Ask your documents**: questions answered only from stored facts, with `[#fact]` citations. Retrieval follows product → BOM → lots, so "where was the aluminium in AMB-230 cast?" names every lot.
- Sensitive, junk, duplicate and superseded files are never sent to the model. Responses are cached, so rebuilds are free and demos repeatable.

## Website, portals and deployment

| URL | Who | What |
|---|---|---|
| `/` | public | Project page, demo logins, public passports |
| `/dashboard` | admin | KPIs, readiness by product, origin value bars, RVC ranges, passport completeness, issues by type, supplier table, company switcher |
| `/flags`, `/product/…`, `/certificate`, `/ask`, … | admin | Evidence review, certificate draft, AI explanations, Ask |
| `/client` | client | Only that customer's products: certificate readiness, proposed HS code, passport link |
| `/dpp/<product>` | public | Buyer view of a passport (what the QR code opens); conflicts hidden until resolved |

Demo logins (change with env vars): `admin@tradeready.demo` / `admin-demo`; clients `<customer>@client.demo` / `client-demo`
(e.g. `brennick@client.demo`, `lindqvist@client.demo`, `detroit@client.demo`). For real use put accounts in `out/users.json`
or `TR_USERS`: `{"you@co.com": {"role": "admin", "password": "..."}, "buyer@cust.com": {"role": "client", "company": "<slug>", "customer": "<customer name>"}}`.

**Deploy to Vercel (no build step, no OCR tools needed on Vercel):**

1. Vercel → *Add New Project* → import this GitHub repo → *Deploy*. That's it: the app runs from the pre-built
   databases in `deploy/db/` (the Lakeshore example is included).
2. To show your own company (e.g. Avonbrook), build it once locally (`python -m tradeready.pipeline --data <folder> --ai`),
   copy `out/<company>.sqlite` into `deploy/db/`, and deploy from your machine with `vercel --prod`
   (company databases other than the example are git-ignored, so they never land on GitHub).
3. Optional, in Vercel → Settings → Environment Variables:
   `TR_SECRET` (any long random string), `TR_ADMIN_PASSWORD`, `TR_CLIENT_PASSWORD`, and for AI `TR_LLM_BASE_URL`,
   `TR_LLM_API_KEY`, `TR_LLM_MODEL`.
4. Optional, to keep review decisions across restarts: Vercel → Storage → add **Upstash Redis (KV)** to the project.
   It sets `KV_REST_API_URL` / `KV_REST_API_TOKEN`, and decisions are stored there automatically.

Only databases are deployed, never the original files (`.vercelignore`); `.env` is never uploaded.

## How it stays universal

| Problem | How it's solved without company-specific code |
|---|---|
| Whose folder is it? | Most frequent letterhead and email domain → "self"; country from address/postal code |
| Who are suppliers/customers? | Vendor/customer masters, supplier lists, BOM supplier columns, letterheads, email domains |
| What is this spreadsheet? | Header row detected and mapped through EN/FR/ES synonyms (`lexicon.py`), then typed: BOM, receiving log, purchases, supplier list, costing, product master, passport draft, drawing register |
| What is this document? | Content signals, not file names: origin certification, supplier declaration, mill certificate, quality certificate, invoice, marketing, email |
| Evidence or claim? | **Who wrote it.** A supplier's certificate or mill report is evidence; our own BOM column, tracker, website or email is a claim to be tested |
| Which product needs what? | Customer country: agreement partner → origin evidence and certificate; EU → Digital Product Passport |
| Which lot went where? | Lot/heat numbers in receiving logs joined to mill certificates; origin, recycled content and CO2 per lot |

## What it catches (same rules, two companies)

**Avonbrook (sponsor data):** a gusset that is 38 % of AMB-240's material cost, called Canadian in five internal places while the distributor says "unknown"; uncertified substitute bolts; HS code blank on the certificate and different on the customer PO; supplier certificates ending before our blanket period; mill reports for only 1 of 5 plate heats; an aluminium lot cast in the UAE (0 % recycled, 8.6 kg CO2e/kg) while the passport draft and website say Québec; a passport mass typo; expired supplier ISO certificate listed as valid; ERP BOM not updated after an engineering change; unapproved suppliers; "100% North American" marketing.

**Lakeshore (generated example):** hinges from a distributor that cannot certify origin while the BOM says Canada; an expired Mexican T-MEC certificate (Spanish); stainless melted in India against "100% Canadian steel"; HS conflict with the customer PO; passport draft mass, recycled content and origin wrong; unapproved suppliers; expired supplier ISO certificate; "just copy last year's certificate".

## Design choices

- **The company stays in control.** Its folder plus one SQLite file per company (`out/<company>.sqlite`). The API and MCP server are read-only. Human review decisions live in `out/<company>.reviews.json` and survive rebuilds.
- **Explainable first, AI second.** Deterministic parsers and rules produce every flag; the LLM adds coverage, summaries, explanations and Q&A, always with sources.
- **Ranges, not verdicts.** Regional value content is shown as a best/worst range; HS codes are suggestions; nothing is a legal determination.

Docs: [ARCHITECTURE](docs/ARCHITECTURE.md) (incl. Payload CMS mapping) · [DEMO](docs/DEMO.md) · [GAME_PLAN](docs/GAME_PLAN.md)
