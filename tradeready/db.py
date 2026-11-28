"""SQLite store sitting next to the company's own folder. One file, easy to back up or delete."""
import json
import sqlite3
from contextlib import contextmanager

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
  id TEXT PRIMARY KEY,            -- path relative to the data room
  sha256 TEXT, ext TEXT, size INTEGER, folder TEXT,
  doc_type TEXT, language TEXT,
  status TEXT,                    -- relevant | junk | sensitive | duplicate | superseded | sponsor
  status_reason TEXT, duplicate_of TEXT,
  n_pages INTEGER, text_method TEXT, doc_date TEXT,
  author TEXT, author_role TEXT,    -- who wrote it: self | supplier | customer | third_party | unknown
  summary TEXT                      -- English summary written by the AI crawler (optional)
);
CREATE TABLE IF NOT EXISTS parties (
  name TEXT PRIMARY KEY, role TEXT, country TEXT, aliases TEXT, source TEXT
);
CREATE TABLE IF NOT EXISTS pages (
  doc_id TEXT, page INTEGER, text TEXT, method TEXT,
  PRIMARY KEY (doc_id, page)
);
CREATE TABLE IF NOT EXISTS facts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  key TEXT UNIQUE,                -- stable key so human reviews survive rebuilds
  subject TEXT, attribute TEXT, value TEXT, unit TEXT,
  doc_id TEXT, page INTEGER, snippet TEXT,
  confidence REAL, method TEXT, extractor TEXT,
  kind TEXT DEFAULT 'evidence',   -- evidence | claim (marketing / internal statement to test)
  status TEXT DEFAULT 'ai_suggested', reviewer TEXT, note TEXT, reviewed_at TEXT
);
CREATE INDEX IF NOT EXISTS facts_subj ON facts(subject, attribute);
CREATE TABLE IF NOT EXISTS products (
  pn TEXT PRIMARY KEY, name TEXT, customer TEXT, customer_pn TEXT, drawing TEXT,
  mass_kg REAL, material_cost REAL, price_cad REAL, price_native REAL, currency TEXT,
  unit_cost REAL, conversion_cost REAL, annual_volume TEXT, market TEXT, customer_country TEXT,
  doc_id TEXT
);
CREATE TABLE IF NOT EXISTS bom_lines (
  product TEXT, source TEXT, line INTEGER, input_pn TEXT, description TEXT,
  qty REAL, uom TEXT, unit_cost REAL, ext_cost REAL, supplier TEXT,
  origin_claim TEXT, hs TEXT, doc_id TEXT, page INTEGER,
  PRIMARY KEY (product, source, line)
);
CREATE TABLE IF NOT EXISTS flags (
  key TEXT PRIMARY KEY, rule TEXT, severity TEXT, product TEXT, subject TEXT,
  title TEXT, detail TEXT, recommendation TEXT, evidence TEXT,
  status TEXT DEFAULT 'open', reviewer TEXT, note TEXT, reviewed_at TEXT
);
"""


@contextmanager
def connect(path=None):
    path = path or config.DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    try:
        yield con
        con.commit()
    finally:
        con.close()


def init(con, reset=False):
    if reset:
        for t in ("documents", "pages", "facts", "products", "bom_lines", "flags", "parties"):
            con.execute(f"DROP TABLE IF EXISTS {t}")
    con.executescript(SCHEMA)


def add_fact(con, subject, attribute, value, doc_id, page=1, snippet="", confidence=0.9,
             method="parser", extractor="", unit=None, kind="evidence"):
    """Insert a fact with provenance. Same (subject, attribute, value, doc) is stored once."""
    value = "" if value is None else str(value).strip()
    key = f"{subject}|{attribute}|{value}|{doc_id}|{page}"
    con.execute(
        """INSERT OR IGNORE INTO facts(key, subject, attribute, value, unit, doc_id, page, snippet,
           confidence, method, extractor, kind) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (key, subject, attribute, value, unit, doc_id, page, (snippet or "")[:400],
         confidence, method, extractor, kind),
    )
    return con.execute("SELECT id FROM facts WHERE key=?", (key,)).fetchone()[0]


def facts(con, subject=None, attribute=None, kind=None, include_rejected=False):
    q, args = "SELECT * FROM facts WHERE 1=1", []
    if subject:
        q += " AND subject=?"; args.append(subject)
    if attribute:
        q += " AND attribute=?"; args.append(attribute)
    if kind:
        q += " AND kind=?"; args.append(kind)
    if not include_rejected:
        q += " AND status!='rejected'"
    return [dict(r) for r in con.execute(q + " ORDER BY confidence DESC, id", args)]


# ---------- human review log (survives rebuilds) ----------

def load_reviews():
    if config.REVIEWS_PATH.exists():
        return json.loads(config.REVIEWS_PATH.read_text())
    return {"facts": {}, "flags": {}}


def save_review(kind, key, status, reviewer, note, when):
    data = load_reviews()
    data.setdefault(kind, {})[key] = {"status": status, "reviewer": reviewer, "note": note, "at": when}
    config.REVIEWS_PATH.parent.mkdir(parents=True, exist_ok=True)
    config.REVIEWS_PATH.write_text(json.dumps(data, indent=2, ensure_ascii=False))


def apply_reviews(con):
    data = load_reviews()
    for key, r in data.get("facts", {}).items():
        con.execute("UPDATE facts SET status=?, reviewer=?, note=?, reviewed_at=? WHERE key=?",
                    (r["status"], r["reviewer"], r["note"], r["at"], key))
    for key, r in data.get("flags", {}).items():
        con.execute("UPDATE flags SET status=?, reviewer=?, note=?, reviewed_at=? WHERE key=?",
                    (r["status"], r["reviewer"], r["note"], r["at"], key))
