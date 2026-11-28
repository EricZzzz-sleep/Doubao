# Architecture

```
 company-controlled storage                                   front doors (read-only)
 ┌──────────────────────────────┐                             ┌─────────────────────────────────┐
 │ <company folder>/ (anything) │                             │ Web UI: review queue, products, │
 │ website/<company>/ (crawl)   │                             │   certificate, passport, Ask    │
 │ <folder>/tradeready.json     │                             │ JSON API /api/*                 │
 └──────────────┬───────────────┘                             │ MCP server (7 tools)            │
                │                                             └───────────────▲─────────────────┘
 ingest ────────┼── native text · OCR (tesseract eng+fra+spa) · cache by file hash      │
 classify ──────┼── type by content · language · junk / sensitive / duplicate / superseded
 profile ───────┼── self (letterhead) · parties (masters, lists, BOMs, domains) · author of each file
 extract ───────┼── tables: header mapping → BOM, receiving, purchases, supplier list, costing, drafts...
                │   documents: certificates, declarations, mill certs, quality certs, invoices, claims, risks
                │   [optional] AI crawler: summaries + quoted facts (dropped if the quote isn't in the file)
                ▼
         out/<company>.sqlite ── analysis (scope by customer country, origin per lot, RVC range, HS, passport)
                ▲                         └── rules → flags (blocker / warning / info, with fact ids)
                └──────── out/<company>.reviews.json (human decisions, survive rebuilds)
```

## Modules

| Module | Role |
|---|---|
| `lexicon.py` | EN/FR/ES column synonyms, table kinds, labels, countries, materials → HS chapter, claim and risk phrases. **Extend here for new languages or document styles.** |
| `ingest.py` | Text per page/sheet; OCR fallback; cache |
| `classify.py` | Document type, language, status; exclusions from `tradeready.json` |
| `profile.py` | Self, parties, aliases, authorship |
| `tables.py` | Header detection and table typing for any xlsx/csv |
| `extract.py` | Facts with provenance; evidence vs claim by author |
| `analysis.py` | Product scope, origin per input/lot, RVC range, tariff-shift indication, HS suggestions, passport |
| `rules.py` | Flags; every one cites fact ids |
| `llm.py` | OpenAI-compatible AI crawler, flag explanations with draft emails, Ask with citations |
| `web/`, `mcp_server.py` | Front doors |

## Data model

| Table | Purpose |
|---|---|
| `documents` | file, type, language, status, author, author_role, AI summary |
| `pages` | text per page/sheet |
| `parties` | name, role (self/supplier/customer/unknown), country, aliases |
| `facts` | subject, attribute, value, file, page, snippet, confidence, method (parser/ocr/vision/llm), kind (evidence/claim), review status |
| `products`, `bom_lines` | products with customer and country; every BOM version found (the most complete is primary) |
| `flags` | severity, detail, recommendation, evidence fact ids, review status |

## Payload CMS mapping

| Payload collection | From | Key fields |
|---|---|---|
| `documents` | `documents` + upload | file, docType, language, status, author, summary |
| `parties` | `parties` | name, role, country, aliases |
| `originCertificates` | incoming + outgoing certifications | direction, parties, goods[], hs, validFrom/To |
| `lots` | mill / lot certificates + receiving | lot, input, origin, recycledPct, carbon |
| `boms` | `bom_lines` | product, source, lines[] |
| `facts` | everything | subject, attribute, value, source → documents, page, quote, confidence, verified |
| `flags` | rules | severity, evidence → facts, status, reviewer |
| `passports` | `analysis.dpp` | product, fields[] (value, status, sources), locale en/fr |

Payload access control would give buyers a read-only, localized `passports` endpoint while reviewers edit
`facts.verified` and `flags.status`: the same human-in-the-loop as the built-in UI.
