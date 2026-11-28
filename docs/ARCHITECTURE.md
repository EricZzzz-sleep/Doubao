# Architecture

```
 company-controlled storage                          front doors (read-only)
 ┌────────────────────────┐                          ┌──────────────────────────┐
 │ data/Avonbrook/ (193)  │                          │ Web review UI (FastAPI)  │
 │ data/website/ (crawl)  │                          │ JSON API  /api/*         │
 └──────────┬─────────────┘                          │ MCP server (6 tools)     │
            │                                        └────────────▲─────────────┘
   ingest ──┼── native text · OCR (tesseract) · cache by hash     │
   classify ┼── type · language · junk/sensitive/duplicate/superseded
   extract ─┼── facts {subject, attribute, value, file, page, snippet, confidence, method, kind}
            ▼                                                     │
      out/avon.sqlite ── analysis (origin per lot/heat, RVC range, HS) ── rules → flags
            ▲                                                     │
            └──────────── reviews.json (human decisions, survive rebuilds)
```

## Data model

| Table | Purpose |
|---|---|
| `documents` | one row per file: type, language, status (`relevant`, `junk`, `sensitive`, `duplicate`, `superseded`, `sponsor`), read method |
| `pages` | text per page/sheet |
| `facts` | every extracted value with provenance. `kind` = `evidence` or `claim`; `status` = `ai_suggested`, `verified`, `rejected` |
| `products`, `bom_lines` | engineering and ERP BOMs, costing |
| `flags` | rule output with severity, detail, recommendation and the fact ids behind it |

## Origin logic (per BOM input)

1. Collect **evidence**: supplier CUSMA certifications, supplier declarations, invoice country-of-origin, mill test reports (via heat numbers in the receiving log), aluminium mill certificates (via lot numbers), vision observations of labels.
2. Collect **claims**: BOM origin column, internal origin tracker, metal-content declaration, receiving-log notes, packing-slip stamps.
3. Status: `originating` (all evidence in CA/US/MX), `non_originating`, `mixed` (by lot), `unknown` (no usable evidence or "various/unknown"). Claims never change the status; disagreements become flags.
4. Regional value content (transaction value and approximate net cost) is reported as a **range**: worst case counts unknown inputs as non-originating.

## Payload CMS mapping (how this plugs into a headless CMS)

Each extractor output maps to one Payload collection; provenance fields are shared.

| Payload collection | From | Key fields |
|---|---|---|
| `documents` | `documents` + upload | file (upload), docType, language, status |
| `supplierCertificates` | CUSMA certifications, ISO certificates | supplier, goods[], hs, blanketFrom/To, validTo |
| `millCertificates` | Ridgeharbour MTRs, Alumarel certificats d'usine | heatOrLot, meltCastCountry, recycledPct, carbon |
| `boms` | engineering + ERP BOMs | product, revision, lines[] (input, qty, cost, supplier) |
| `facts` | everything else | subject, attribute, value, source (relationship → documents), page, snippet, confidence, verified |
| `flags` | rules | severity, evidence (relationship → facts), status, reviewer |
| `passports` | `analysis.dpp` | product, fields[] (value, status, sources), locale en/fr |

Payload's access control would give the buyer a read-only, locale-aware `passports` endpoint, while reviewers edit `facts.verified` and `flags.status`: the same human-in-the-loop as the web UI here.

## Extending

- New document family: add a function in `extract.py` that calls `db.add_fact(...)` with the file and page.
- New check: add a block in `rules.py` that calls `flag(...)` with the fact ids that justify it.
- Different product line: the analysis is generic over `bom_lines`; only the passport field list is AMB-230 specific.
