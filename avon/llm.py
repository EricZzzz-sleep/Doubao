"""Optional AI layer. Used only when ANTHROPIC_API_KEY is set; the demo runs fully without it.

  python -m avon.llm classify   # ask the model about files the rules left as 'other'
  python -m avon.llm extract    # schema-guided extraction for documents without a parser
  python -m avon.llm vision     # describe photos/stamps OCR can't read -> annotations/vision_observations.json

Everything the model returns is stored as method='llm' / 'vision', status 'ai_suggested',
with the source file and page. A person must verify it in the review UI before it counts.
Sensitive and junk files are never sent.
"""
import base64
import json
import sys

from . import db
from .config import ANTHROPIC_API_KEY, LLM_MODEL, ROOT
from .ingest import file_path

EXTRACT_SCHEMA = """Return JSON: {"facts": [{"subject": "...", "attribute": "...", "value": "...",
"page": 1, "snippet": "exact text from the document", "confidence": 0.0-1.0}]}
Subjects: product numbers (AMB-xxx), input part numbers (RM-/PC-/HW-/CN-), supplier names,
LOT:<lot>, HEAT:<heat>. Attributes: origin, cast_country, melt_country, recycled_pct, hs,
valid_to, mass_kg, price, note. Only facts literally supported by the text. Translate values to English,
keep the snippet in the original language."""


def _client():
    if not ANTHROPIC_API_KEY:
        sys.exit("Set ANTHROPIC_API_KEY to use the optional AI layer.")
    import anthropic  # pip install anthropic
    return anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)


def _ask(client, content, max_tokens=2000):
    r = client.messages.create(model=LLM_MODEL, max_tokens=max_tokens,
                               messages=[{"role": "user", "content": content}])
    text = r.content[0].text
    return json.loads(text[text.find("{"): text.rfind("}") + 1])


def classify_others():
    c = _client()
    with db.connect() as con:
        for d in con.execute("SELECT id FROM documents WHERE doc_type='other' AND status='relevant'").fetchall():
            text = "\n".join(r["text"] for r in con.execute("SELECT text FROM pages WHERE doc_id=?", (d["id"],)))[:6000]
            out = _ask(c, f"What kind of business document is this? Reply JSON "
                          f'{{"doc_type": "...", "language": "..."}}\n\n{text}', 200)
            con.execute("UPDATE documents SET doc_type=? WHERE id=?", (out["doc_type"] + " (llm)", d["id"]))
            print(d["id"], "->", out)


def extract(doc_ids=None):
    c = _client()
    with db.connect() as con:
        ids = doc_ids or [r["id"] for r in con.execute(
            "SELECT id FROM documents WHERE status='relevant' AND id NOT IN (SELECT DISTINCT doc_id FROM facts) "
            "AND doc_type IN ('invoice','mill_certificate','iso_certificate','packing_slip','spec_sheet')")]
        for did in ids:
            pages = con.execute("SELECT page, text FROM pages WHERE doc_id=? ORDER BY page", (did,)).fetchall()
            text = "\n".join(f"--- page {p['page']} ---\n{p['text']}" for p in pages)[:12000]
            out = _ask(c, EXTRACT_SCHEMA + "\n\nDOCUMENT " + did + "\n" + text)
            for f in out.get("facts", []):
                db.add_fact(con, f["subject"], f["attribute"], f["value"], did, f.get("page", 1),
                            f.get("snippet", ""), float(f.get("confidence", 0.6)), method="llm", extractor="llm")
            print(did, len(out.get("facts", [])), "facts")


def vision():
    c = _client()
    path = ROOT / "annotations" / "vision_observations.json"
    data = json.loads(path.read_text())
    with db.connect() as con:
        photos = [r["id"] for r in con.execute(
            "SELECT id FROM documents WHERE status='relevant' AND ext IN ('.jpg','.jpeg','.png') "
            "AND id LIKE '03_Purchasing/%'")]
    for did in photos:
        img = base64.b64encode(file_path(did).read_bytes()).decode()
        out = _ask(c, [
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg" if did.endswith("jpg") else "image/png",
                                         "data": img}},
            {"type": "text", "text": 'Describe any country-of-origin markings, labels, stamps, lot or heat numbers. '
                                     'Reply JSON {"origin_marking": "...", "snippet": "what you see", "confidence": 0-1}'}], 400)
        data["observations"] = [o for o in data["observations"] if o["doc_id"] != did] + [{
            "doc_id": did, "subject": did.rsplit("/", 1)[-1], "attribute": "origin_marking",
            "value": out.get("origin_marking", ""), "snippet": out.get("snippet", ""),
            "confidence": float(out.get("confidence", 0.5))}]
        print(did, out)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    {"classify": classify_others, "extract": extract, "vision": vision}[sys.argv[1] if len(sys.argv) > 1 else "extract"]()
