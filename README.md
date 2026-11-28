# TradeReady

**Prove where it's from. Ship it with proof.**
K-Dub Hacks 2026 · Track A: Your Data, Working for You

Only 38 % of U.S. imports from Canada went in under CUSMA in 2024, even though the duty-free list covered about
94 % of Canadian exports (RBC Economics, 2025). Small manufacturers skip the rules-of-origin paperwork because the
evidence is buried in invoices, mill certificates, emails and spreadsheets, in two or three languages.

TradeReady reads a small manufacturer's website and its messy document folder, traces every input to a supplier
and a country of origin, and turns that into a **CUSMA certification of origin** and an **EU Digital Product
Passport**. Every value links to the page it came from, a person approves what the AI proposes, and the data stays
in the company's own folder.

**Live demo:** _add the Vercel URL here_ · **Video:** _add the YouTube link here_

## Demo logins

The sign-in page has one-click buttons for each role.

| Role | Email | Password | Sees |
|---|---|---|---|
| Manufacturer admin | `admin@tradeready.demo` | `admin-demo` | Everything: overview, review queue, products, certificate, documents, Ask AI |
| Buyer (US, CUSMA) | `brennick@client.demo` | `client-demo` | Only their products: certificate status, proposed HS code, blanket period |
| Buyer (EU, passport) | `lindqvist@client.demo` | `client-demo` | Only their products, with a link to the passport |
| Anyone | no login | | Public passport pages (`/dpp/<product>`), which open from the QR code |

## Architecture

```mermaid
flowchart LR
  A["Company folder + website<br/>PDF · scans · photos · xlsx · email<br/>EN / FR / ES"] --> B["Read<br/>pdftotext · Tesseract OCR"]
  B --> C["Understand<br/>who is 'us', suppliers, customers<br/>what each file is"]
  C --> D["Extract facts<br/>rules + LLM crawler<br/>quote must exist in the file"]
  D --> E[("SQLite per company<br/>facts · products · BOMs<br/>lots · certificates")]
  E --> F["Analyse<br/>origin per input and lot<br/>RVC range · tariff shift · HS"]
  F --> G["Rules raise findings<br/>blocker / warning / info"]
  G --> H["Human review<br/>decision + name"]
  E --> I["Front doors<br/>web app · JSON API · MCP server"]
  H --> I
```

- **Evidence or claim is decided by who wrote it.** A supplier's mill certificate is evidence. The company's own
  BOM column, tracker, website or email is a claim to be tested.
- **Not tied to one company.** Column headers are mapped through EN/FR/ES synonyms and documents are typed by
  content, not file names. The same code runs on the sponsor's Avonbrook data and on
  `examples/lakeshore_fabrication`, a second invented manufacturer with different files and problems.
- **Ranges, not verdicts.** Regional value content is a worst-to-best range, HS codes are suggestions, and nothing
  is a legal determination.
- **Headless CMS (Payload).** Each table (documents, facts, products, flags) maps to a Payload collection, and the
  JSON API is the read layer a Payload site or a buyer's agent would call. See [ARCHITECTURE](docs/ARCHITECTURE.md).

## Models and services

| Used for | What |
|---|---|
| Text and OCR | `pdftotext` (Poppler), Tesseract (eng, fra, spa), pypdf as a fallback |
| Generative AI | Any OpenAI-compatible endpoint; we used `spur-glm-5-3` via the event's credits. It crawls documents for facts, explains findings, drafts the email asking a supplier for what's missing, and answers questions with fact citations |
| App | Python, FastAPI, Jinja2, SQLite, QR codes |
| Hosting | Vercel (Python function); optional Upstash Redis (Vercel KV) keeps review decisions |
| Agents | MCP server (`python -m tradeready.mcp_server`) with read-only tools such as `certificate_readiness` and `get_part_origin` |

The AI never decides alone: a proposed fact is kept only if its quote is found in the document, it starts as
"AI-suggested", and sensitive or junk files are never sent to the model.

## Setup

```bash
pip install -r requirements.txt
sudo apt install poppler-utils tesseract-ocr tesseract-ocr-fra tesseract-ocr-spa   # macOS: brew install poppler tesseract tesseract-lang

python -m tradeready.pipeline --data /path/to/company-folder        # rules only, offline
python -m tradeready.pipeline --data /path/to/company-folder --ai   # + AI crawler (needs .env)
TR_DATA=/path/to/company-folder uvicorn tradeready.web.app:app       # http://localhost:8000
```

Or `scripts/run_local.sh`, which starts the site first and builds in the background.
To try it without the sponsor data: `python examples/make_lakeshore.py`, then build `examples/lakeshore_fabrication`.
Tests: `pytest -q`.

For AI, create `.env` (git-ignored; never commit keys):

```
TR_LLM_BASE_URL=https://your-endpoint/v1
TR_LLM_API_KEY=sk-...
TR_LLM_MODEL=model-name
```

### Deploy to Vercel

1. Vercel → Add New Project → import this repo → "Import single project" → Deploy. No build step: the app runs
   from the pre-built databases in `deploy/db/`.
2. To show Avonbrook, build it locally, then run `scripts/deploy_vercel.sh`, which copies `out/*.sqlite` into
   `deploy/db/` and deploys from your machine. The sponsor data never goes to GitHub.
3. Optional environment variables: `TR_SECRET`, `TR_ADMIN_PASSWORD`, `TR_CLIENT_PASSWORD`, and
   `TR_LLM_BASE_URL` / `TR_LLM_API_KEY` / `TR_LLM_MODEL` for AI.

## What it catches in the Avonbrook data

- A gusset worth 38 % of AMB-240's material cost, called Canadian in five internal records, while the distributor
  says "unknown" and the carton label is torn.
- An aluminium lot cast in the UAE (0 % recycled, 8.6 kg CO2e/kg), while the passport draft and website say Québec.
- A blank HS code on the certificate that differs from the customer's PO; uncertified substitute bolts; mill
  reports for only 1 of 5 plate heats; supplier certificates ending before the blanket period; an expired ISO
  certificate listed as valid; a passport mass typo; "100% North American" marketing.

## What we'd build next

- **Supplier portal:** send the drafted email as a link where the supplier uploads the missing declaration, which
  then clears the finding automatically.
- **More agreements and passports:** CETA and CPTPP rules of origin, and the EU battery and textile passport schemas.
- **Live connectors:** read straight from the ERP, email inbox and shared drive instead of a folder export.
- **Broker sign-off:** a customs broker confirms HS codes and signs inside the app, keeping an audit trail.
- **Payload CMS:** publish verified passports as Payload collections for the company's own website.

Docs: [ARCHITECTURE](docs/ARCHITECTURE.md) · [DEMO script](docs/DEMO.md)
