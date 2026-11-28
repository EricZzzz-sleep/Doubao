"""Paths and settings. Point it at ANY manufacturer's folder:

    python -m tradeready.pipeline --data /path/to/company-folder

Optional overrides in <folder>/tradeready.json or ./tradeready.json, for example:
    {"company": "Acme Fabrication Ltd.", "as_of": "2026-11-28", "agreement": "CUSMA"}
Everything else (suppliers, customers, parts, lots, languages) is discovered from the documents.
"""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _default_data():
    env = os.environ.get("TR_DATA")
    if env:
        return Path(env)
    base = ROOT / "data"
    subs = sorted(p for p in base.iterdir() if p.is_dir() and p.name != "website") if base.exists() else []
    return subs[0] if subs else base


DATA_DIR = _default_data()
OUT_DIR = Path(os.environ.get("TR_OUT", ROOT / "out"))


def set_data_dir(path):
    """Switch company folder (each company gets its own database and review log)."""
    global DATA_DIR, DB_PATH, REVIEWS_PATH, WEBSITE_DIR, SETTINGS
    DATA_DIR = Path(path).resolve()
    _derive()


def _derive():
    global DB_PATH, REVIEWS_PATH, WEBSITE_DIR, CACHE_DIR, SETTINGS, AS_OF, PUBLIC_BASE_URL
    slug = DATA_DIR.name.lower().replace(" ", "_") or "company"
    DB_PATH = Path(os.environ.get("TR_DB", OUT_DIR / f"{slug}.sqlite"))
    REVIEWS_PATH = Path(os.environ.get("TR_REVIEWS", OUT_DIR / f"{slug}.reviews.json"))
    WEBSITE_DIR = Path(os.environ.get("TR_WEBSITE", DATA_DIR.parent / "website" / slug))
    CACHE_DIR = OUT_DIR / "cache"
    SETTINGS = {}
    for p in (ROOT / "tradeready.json", DATA_DIR / "tradeready.json"):
        if p.exists():
            SETTINGS.update(json.loads(p.read_text()))
    AS_OF = os.environ.get("TR_AS_OF", SETTINGS.get("as_of", "2026-11-28"))
    PUBLIC_BASE_URL = os.environ.get("TR_PUBLIC_URL", SETTINGS.get("public_url", "http://localhost:8000"))


DB_PATH = REVIEWS_PATH = WEBSITE_DIR = CACHE_DIR = None
SETTINGS, AS_OF, PUBLIC_BASE_URL = {}, "", ""
_derive()

# Optional: an LLM is only used if a key is present. The demo never depends on it.
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
LLM_MODEL = os.environ.get("TR_LLM_MODEL", "claude-sonnet-5-5")
