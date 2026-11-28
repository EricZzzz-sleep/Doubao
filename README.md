# TradeReady

**Know what you can ship. Fix what you can’t.**
K-Dub Hacks 2026 · Track A: Your Data, Working for You

Canadian manufacturers often pay duties they don't owe because proving where their parts come from means
digging through invoices, certificates and spreadsheets. TradeReady reads that folder for them and answers one
question per product: **is it ready for a duty-free CUSMA certificate or an EU product passport, and if not, what's
missing?** Then the AI writes the email to the supplier who has the missing document.

**Live demo:** _add the Vercel URL here_ · **Video:** _add the YouTube link here_

## Try it

Click **Try the demo**, then pick a role. No typing needed.

| Role | Email | Password |
|---|---|---|
| Manufacturer | `admin@tradeready.demo` | `admin-demo` |
| Buyer (US) | `brennick@client.demo` | `client-demo` |
| Buyer (EU) | `lindqvist@client.demo` | `client-demo` |

The manufacturer has five pages:

- **Home:** each product, ready to ship or not.
- **To fix:** what's missing, in plain words, with the email to the supplier already written by the AI.
- **Add files:** drop in new invoices or certificates (or a zip); everything is re-read and problems clear by
  themselves when the proof arrives.
- **Export documents:** the CUSMA certificate of origin and the EU product passport as PDFs (English or French), plus
  a proof pack zip with the source documents. Stamped DRAFT until the problems are fixed.
- **Ask a question:** answers from your own documents, with sources.

Buyers see only their own products. Product passports are public and open from a QR code.

## How it works

```mermaid
flowchart LR
  A["Company folder + website<br/>PDFs, scans, spreadsheets, emails<br/>English / French / Spanish"] --> B["Read<br/>text + OCR"]
  B --> C["Understand<br/>who wrote each file<br/>suppliers, customers, products"]
  C --> D["Extract facts<br/>rules + AI<br/>every fact keeps its source page"]
  D --> E[("One database<br/>per company")]
  E --> F["Check<br/>where each part is from<br/>what's missing or contradicts"]
  F --> G["Person decides<br/>fixed / accept risk"]
  G --> H["Website · PDF certificate + passport · proof pack · MCP server for buyers' AI agents"]
  N["New files dropped in"] --> B
```

- **Proof versus our own word.** A supplier's certificate counts as proof. The company's own spreadsheets, website
  and emails are checked against it. That is how it caught a part called "Canadian" in five internal files that no
  supplier document backs up.
- **Works for any small manufacturer.** Nothing is tied to file names or one company's layout. The same code runs on
  the sponsor's Avonbrook data and on a second invented company in `examples/`.
- **Stays current.** New invoices and certificates dropped into the folder are read again automatically; a renewed
  supplier certificate makes its problem disappear.
- **The AI never decides alone.** It keeps a fact only if the quote is really in the document, a person approves
  every decision, and private files are never sent to it.
- **Headless CMS (Payload).** Each table (documents, suppliers, lots, products, passports) maps to a Payload
  collection, with buyers getting read-only access to passports.

## Models and services

- **AI:** any OpenAI-compatible model; we used `spur-glm-5-3` from the event credits. It reads documents for facts,
  explains each problem in plain words, drafts supplier emails, and answers questions with sources.
- **Reading files:** Poppler `pdftotext` and Tesseract OCR (English, French, Spanish).
- **App:** Python, FastAPI, SQLite, ReportLab (PDFs). **Hosting:** Vercel.
- **For AI agents:** an MCP server (`python -m tradeready.mcp_server`) so a buyer's agent can ask whether a part qualifies.

## Setup

```bash
bash scripts/run_local.sh path/to/fabieworks.zip    # installs, builds, and starts http://localhost:8000

# or, for any company folder:
pip install -r requirements.txt
python -m tradeready.pipeline --data /path/to/company-folder --ai
TR_DATA=/path/to/company-folder uvicorn tradeready.web.app:app
```

For AI, add a `.env` file (never commit it):

```
TR_LLM_BASE_URL=https://your-endpoint/v1
TR_LLM_API_KEY=sk-...
TR_LLM_MODEL=model-name
```

**Deploy:** build Avonbrook locally, then run `scripts/deploy_vercel.sh`. It uploads the built database (never the
original files) to Vercel. The sponsor data stays off GitHub.

## What we'd build next

- A supplier upload link inside the drafted email, so the supplier drops the proof in directly.
- More trade agreements (CETA, CPTPP) and more EU passport types (batteries, textiles).
- Reading straight from the ERP, inbox and shared drive instead of a folder.
- Customs broker sign-off inside the app.
