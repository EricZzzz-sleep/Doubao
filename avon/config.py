"""Paths and settings. Everything stays inside folders the company controls."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("AVON_DATA", ROOT / "data" / "Avonbrook"))
WEBSITE_DIR = Path(os.environ.get("AVON_WEBSITE", ROOT / "data" / "website"))
OUT_DIR = Path(os.environ.get("AVON_OUT", ROOT / "out"))
DB_PATH = Path(os.environ.get("AVON_DB", OUT_DIR / "avon.sqlite"))
CACHE_DIR = OUT_DIR / "cache"
# Review decisions live in their own file so a rebuild never loses human work.
REVIEWS_PATH = Path(os.environ.get("AVON_REVIEWS", ROOT / "reviews.json"))
PUBLIC_BASE_URL = os.environ.get("AVON_PUBLIC_URL", "http://localhost:8000")

# "As of" date for expiry checks. Defaults to the hackathon weekend so the demo is reproducible.
AS_OF = os.environ.get("AVON_AS_OF", "2026-11-28")

# Optional: an LLM is only used if a key is present. The demo never depends on it.
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
LLM_MODEL = os.environ.get("AVON_LLM_MODEL", "claude-sonnet-5-5")

USMCA = {"CA", "US", "MX"}
COUNTRY_ALIASES = {
    "canada": "CA", "canada (québec)": "CA", "canada (quebec)": "CA", "québec": "CA", "quebec": "CA",
    "canada (qc)": "CA", "usa": "US", "united states": "US", "u.s.": "US", "us": "US",
    "mexico": "MX", "méxico": "MX", "mx": "MX", "taiwan": "TW", "south korea": "KR",
    "republic of korea": "KR", "korea": "KR", "émirats arabes unis": "AE",
    "united arab emirates": "AE", "uae": "AE", "china": "CN",
}


def country_code(text: str | None) -> str | None:
    """Map free-text origin to ISO-2. Returns None for unknown/various."""
    if not text:
        return None
    t = text.strip().lower().rstrip("?").strip()
    if any(w in t for w in ("unknown", "various", "inconnu", "domestic stock")):
        return None
    if t in COUNTRY_ALIASES:
        return COUNTRY_ALIASES[t]
    for k, v in COUNTRY_ALIASES.items():
        if k in t:
            return v
    return None
