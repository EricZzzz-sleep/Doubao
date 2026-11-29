"""Generative AI layer, for any OpenAI-compatible endpoint.

Configure in .env (git-ignored) or the environment:
    TR_LLM_BASE_URL=https://.../v1
    TR_LLM_API_KEY=sk-...
    TR_LLM_MODEL=model-name
    TR_ASK_API_KEY=sk-...        (optional: a separate key for "Ask a question")

What it does (all optional; the rule-based pipeline works without it):
  * AI crawler: reads every relevant document (any language), writes an English summary and proposes facts.
    A fact is kept only if its quote is literally found in the document: no quote, no fact.
  * Explain a flag in plain language and draft the email to the supplier/customer that would resolve it.
  * Ask: answer a question using only stored facts, with [#fact] citations.

Never sent to the model: documents marked sensitive, junk, duplicate, superseded or excluded.
Everything the model proposes is stored as method='llm', status 'ai_suggested' until a person verifies it.
Responses are cached by prompt hash in out/cache/llm/, so a rebuild costs nothing and demos are repeatable.
"""
import hashlib
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor

from . import config, db
from .lexicon import fold
from .profile import Profile


def _load_env():
    p = config.ROOT / ".env"
    if p.exists():
        for line in p.read_text().splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


_load_env()
BASE_URL = os.environ.get("TR_LLM_BASE_URL", "")
API_KEY = os.environ.get("TR_LLM_API_KEY", "")
MODEL = os.environ.get("TR_LLM_MODEL", "spur-glm-5-3")
ASK_API_KEY = os.environ.get("TR_ASK_API_KEY", "") or API_KEY   # optional separate key for "Ask a question"


def available(key=None) -> bool:
    return bool(BASE_URL and (key or API_KEY))


_clients = {}


def client(key=None):
    key = key or API_KEY
    if key not in _clients:
        from openai import OpenAI
        _clients[key] = OpenAI(base_url=BASE_URL, api_key=key, timeout=120)
    return _clients[key]


def chat_json(system: str, user: str, max_tokens=1800, key=None) -> dict:
    digest = hashlib.sha256(f"{MODEL}|{system}|{user}".encode()).hexdigest()
    cache = config.OUT_DIR / "cache" / "llm" / f"{digest}.json"
    if cache.exists():
        return json.loads(cache.read_text())
    if not available(key):
        raise RuntimeError("No LLM endpoint or API key configured for this request")
    out, last = {}, ""
    for attempt in range(2):
        r = client(key).chat.completions.create(
            model=MODEL, max_tokens=max_tokens, temperature=0,
            messages=[{"role": "system", "content": system + "\nReply with one JSON object only."},
                      {"role": "user", "content": user}],
            extra_body={"reasoning_effort": "low"})
        last = r.choices[0].message.content or ""
        m = re.search(r"\{.*\}", last, re.S)
        if m:
            try:
                out = json.loads(m.group(0))
                break
            except json.JSONDecodeError:
                pass
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(out, ensure_ascii=False))
    return out


# ------------------------------------------------------------------ AI crawler

ATTRS = ["origin", "recycled_pct", "carbon_kgco2e_per_kg", "hs", "valid_to", "mass_kg", "supplier", "price",
         "lot", "certifies_origin", "requirement", "risk", "note"]

CRAWL_SYSTEM = """You read documents from a small manufacturer's files (invoices, certificates, mill test reports,
purchase orders, emails, procedures, spec sheets; English, French or Spanish). You help prove where products
and materials come from and what they are made of. Be literal: never guess."""


def _crawl_prompt(doc, text, prof, codes):
    parties = ", ".join(sorted({prof.short(n) for n in prof.parties})[:40])
    return f"""Document: {doc['id']}
Known company (us): {prof.self_name}
Known parties: {parties}
Known part/lot codes (use these exact spellings as subjects when they apply): {', '.join(codes[:120])}

Return JSON:
{{"doc_type": "short type", "language": "en|fr|es|...", "author": "organisation that issued it",
  "summary_en": "2 sentences in English: what it is and why it matters for origin/compliance",
  "facts": [{{"subject": "part code, LOT:<lot or heat>, a party name, or SELF", "attribute": one of {ATTRS},
             "value": "normalised value in English", "quote": "exact words copied from the document"}}]}}
At most 12 facts. Only facts about origin, materials, lots/heats, certificates and their validity, HS codes,
mass, recycled content, carbon, customer requirements, or risky statements. "quote" MUST be copied verbatim.
Ignore page footers, disclaimers and boilerplate (e.g. "sample document", "fictitious company").

--- DOCUMENT TEXT ---
{text[:7000]}"""


def _quote_ok(quote, text):
    q = fold(quote)
    return len(q) >= 4 and q in fold(text)


def ai_crawl(con, limit=None, workers=6, verbose=True):
    prof = Profile(con)
    codes = sorted({r["input_pn"] for r in con.execute("SELECT DISTINCT input_pn FROM bom_lines")} |
                   {r["pn"] for r in con.execute("SELECT pn FROM products")} |
                   {f["subject"] for f in db.facts(con) if f["subject"].startswith("LOT:")})
    docs = [dict(r) for r in con.execute("SELECT * FROM documents WHERE status='relevant' ORDER BY id")]
    jobs = []
    for d in docs[:limit] if limit else docs:
        text = "\n".join(r["text"] for r in con.execute(
            "SELECT text FROM pages WHERE doc_id=? ORDER BY page", (d["id"],)))
        if len(text.strip()) > 40:
            jobs.append((d, text))

    def work(job):
        d, text = job
        try:
            return d, text, chat_json(CRAWL_SYSTEM, _crawl_prompt(d, text, prof, codes))
        except Exception as e:  # keep crawling
            return d, text, {"error": str(e)[:200]}

    kept = dropped = 0
    with ThreadPoolExecutor(workers) as ex:
        for d, text, out in ex.map(work, jobs):
            if out.get("summary_en"):
                con.execute("UPDATE documents SET summary=? WHERE id=?", (out["summary_en"][:600], d["id"]))
            kind = "claim" if d["author_role"] in ("self", "customer") else "evidence"
            for f in out.get("facts", [])[:12]:
                if not isinstance(f, dict) or not f.get("subject") or not f.get("quote"):
                    continue
                if f.get("attribute") not in ATTRS or not _quote_ok(f["quote"], text) or \
                        re.search(r"fictitious|fictive|sample document", fold(f["quote"])):
                    dropped += 1
                    continue
                db.add_fact(con, str(f["subject"]).strip(), f"ai:{f['attribute']}", f.get("value"), d["id"], 1,
                            f["quote"], 0.6, method="llm", extractor="ai_crawler", kind=kind)
                kept += 1
    if verbose:
        print(f"ai crawler: {len(jobs)} documents read, {kept} facts kept, {dropped} dropped (quote not found)")


# ------------------------------------------------------------------ explain a flag

def explain_flag(con, key):
    f = con.execute("SELECT * FROM flags WHERE key=?", (key,)).fetchone()
    if not f:
        return {"error": "unknown flag"}
    ids = json.loads(f["evidence"] or "[]")
    ev = [dict(r) for r in con.execute(f"SELECT * FROM facts WHERE id IN ({','.join('?' * len(ids))})", ids)] if ids else []
    prof = Profile(con)
    evidence = "\n".join(f"[#{e['id']}] {e['subject']} {e['attribute']} = {e['value']} "
                         f"(source {e['doc_id']}: \"{e['snippet'][:160]}\")" for e in ev[:12])
    out = chat_json(
        "You help the owner of a small factory who is busy and is not a trade expert. Use everyday words, short "
        "sentences and no jargon or abbreviations. Never show codes like [#12]; call documents what they are (the "
        "packing slip, the supplier's letter). Do not give legal conclusions; say what proof is missing and who has it.",
        f"""Our company: {prof.self_name}
Issue ({f['severity']}): {f['title']}
Detail: {f['detail']}
Suggested action: {f['recommendation']}
Evidence:
{evidence or '(none)'}

Return JSON: {{"explanation": "2-3 short sentences in plain words: what is wrong and how we know",
"why_it_matters": "1 sentence: what it could cost if ignored",
"next_step": "1 sentence", "email": {{"to": "the company or person to write to, by name",
"subject": "...", "body": "friendly email under 120 words asking for exactly the missing document, signed by our company"}}}}""", 1500)
    strip = lambda t: re.sub(r"\s*\[#\d+\](?:\s*\[#\d+\])*", "", t) if isinstance(t, str) else t
    for k in ("explanation", "why_it_matters", "next_step"):
        out[k] = strip(out.get(k))
    if isinstance(out.get("email"), dict):
        out["email"] = {k: strip(v) for k, v in out["email"].items()}
    return out


# ------------------------------------------------------------------ ask

def _structured(con, q):
    """Facts reached through the product structure: product -> BOM inputs -> lots/heats -> their origin."""
    prods = [r["pn"] for r in con.execute("SELECT pn FROM products") if r["pn"].lower() in q.lower()]
    items = {r["input_pn"] for r in con.execute("SELECT DISTINCT input_pn FROM bom_lines")
             if r["input_pn"].lower() in q.lower()}
    for pn in prods:
        items |= {r["input_pn"] for r in con.execute("SELECT DISTINCT input_pn FROM bom_lines WHERE product=?", (pn,))}
    lots = {f["subject"] for f in db.facts(con, attribute="input") if f["value"] in items and f["subject"].startswith("LOT:")}
    keep = {"origin", "recycled_pct", "carbon_kgco2e_per_kg", "origin_certificate_valid_to", "supplier", "note",
            "mass_kg", "hs_stated", "hs_on_certificate", "customer_requirement", "description", "certifies_origin",
            "origin_marking", "origin_claim_stamp", "received"}
    out = []
    for s in list(prods) + sorted(items) + sorted(lots):
        out += [f for f in db.facts(con, s) if f["attribute"] in keep or f["attribute"].startswith("ai:")]
    return out


def _retrieve(con, q, k=40):
    words = [w for w in re.findall(r"[a-z0-9-]{3,}", fold(q)) if w not in {"the", "and", "for", "what", "which",
                                                                            "does", "with", "from", "are", "our"}]
    structured = _structured(con, q)[:70]
    seen = {f["id"] for f in structured}
    scored = []
    for f in db.facts(con):
        if f["id"] in seen:
            continue
        hay = fold(f"{f['subject']} {f['attribute']} {f['value']} {f['snippet']}")
        s = sum(hay.count(w) for w in words)
        if s:
            scored.append((s + (1 if f["kind"] == "evidence" else 0), f))
    scored.sort(key=lambda x: -x[0])
    flags = [dict(r) for r in con.execute("SELECT key, severity, title, detail FROM flags WHERE status='open'")
             if any(w in fold(r["title"] + " " + r["detail"]) for w in words)]
    return structured + [f for _, f in scored[:max(10, k - len(structured))]], [f for f in flags if f["severity"] != "blocker"][:8]


def _summary(con):
    """What the app has already worked out, product by product: every part, its supplier, where each
    delivered batch was made, and how much of the cost it is. Given to every question, so answers about
    materials or countries never depend on the right word matching the right document."""
    from . import analysis
    prof, lines = Profile(con), []
    for pn in analysis.trade_products(con) + analysis.passport_products(con):
        p = analysis.product(con, pn) or {}
        bom = analysis.bom(con, pn)
        total = sum(b["ext_cost"] or 0 for b in bom) or None
        need = "CUSMA certificate" if pn in analysis.trade_products(con) else "EU product passport"
        lines.append(f"{pn} {p.get('name')} (customer {prof.short(p.get('customer'))}, {p.get('customer_country')}; needs {need}):")
        for b in bom:
            o = analysis.input_origin(con, b["input_pn"], b["uom"])
            batches = ", ".join(f"{u['id'].replace('LOT:', 'batch ')} {u['country'] or 'unknown'}" for u in o["units"])
            share = f", {100 * (b['ext_cost'] or 0) / total:.0f}% of material cost" if total else ""
            lines.append(f"  - {b['input_pn']} {b['description']} from {prof.short(b['supplier']) if b['supplier'] else '?'}: "
                         f"proven origin {', '.join(o['countries']) or 'none'} ({o['status']}){share}"
                         + (f"; by batch: {batches}" if batches else "")
                         + (f"; our own records claim {', '.join(sorted({c['value'] for c in o['claims']}))}" if o["claims"] else ""))
    return "\n".join(lines)


def ask(con, question):
    facts, flags = _retrieve(con, question)
    ctx = "\n".join(f"[#{f['id']}] ({f['kind']}) {f['subject']} · {f['attribute']} = {f['value']} — "
                    f"{f['doc_id'].rsplit('/', 1)[-1]}: \"{(f['snippet'] or '')[:140]}\"" for f in facts)
    blockers = [dict(r) for r in con.execute("SELECT key, severity, title FROM flags WHERE status='open' AND severity='blocker'")]
    seen = {x["key"] for x in blockers}
    fl = "\n".join(f"- [{x['severity']}] {x['title']}" for x in blockers + [x for x in flags if x["key"] not in seen])
    out = chat_json(
        "Answer a busy factory owner's questions about their products and supply chain, using ONLY the product "
        "summary, facts and open issues given. The product summary is already worked out from supplier documents: "
        "trust it for where parts and batches come from. Supplier evidence outranks the company's own claims. "
        "Batches of the same part can come from different countries: name each one. 2-4 short sentences in plain "
        "words, under 110 words. Cite facts as [#id] when you use them. If something is not shown, say what is missing.",
        f"Question: {question}\n\nProduct summary:\n{_summary(con)}\n\nFacts:\n{ctx or '(none found)'}\n\n"
        f"Open issues:\n{fl or '(none)'}\n\n"
        'Return JSON: {"answer": "...", "cited": [ids], "confidence": "high|medium|low"}', 1500, key=ASK_API_KEY)
    valid = {f["id"] for f in facts}
    out["cited"] = [i for i in out.get("cited", []) if isinstance(i, int) and i in valid]
    out["facts"] = [f for f in facts if f["id"] in out["cited"]]
    return out


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "crawl"
    with db.connect() as con:
        if cmd == "crawl":
            ai_crawl(con, int(sys.argv[2]) if len(sys.argv) > 2 else None)
        elif cmd == "ask":
            print(json.dumps(ask(con, " ".join(sys.argv[2:])), indent=2, ensure_ascii=False, default=str)[:3000])
        elif cmd == "explain":
            print(json.dumps(explain_flag(con, sys.argv[2]), indent=2, ensure_ascii=False))
