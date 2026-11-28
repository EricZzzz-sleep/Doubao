"""Vercel entry point. Zero build step: the app runs from pre-built company databases.

  deploy/db/*.sqlite   one file per company (Lakeshore ships in the repo; drop in more, e.g. avonbrook.sqlite)

Vercel's disk is read-only, so the databases are copied to /tmp on a cold start. Review decisions are kept in
Vercel KV / Upstash Redis when KV_REST_API_URL and KV_REST_API_TOKEN are set (one click in the Vercel dashboard).
"""
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUT = Path("/tmp/tradeready-out")
OUT.mkdir(parents=True, exist_ok=True)
for src in (ROOT / "deploy" / "db", ROOT / "out"):
    for f in src.glob("*.sqlite") if src.exists() else []:
        if not (OUT / f.name).exists():
            shutil.copy2(f, OUT / f.name)
# AI answers prepared locally (scripts/deploy_vercel.sh copies them), so explanations open instantly
llm_src, llm_dst = ROOT / "deploy" / "llm", OUT / "cache" / "llm"
if llm_src.exists():
    llm_dst.mkdir(parents=True, exist_ok=True)
    for f in llm_src.glob("*.json"):
        if not (llm_dst / f.name).exists():
            shutil.copy2(f, llm_dst / f.name)
os.environ.setdefault("TR_OUT", str(OUT))

from tradeready.web.app import app  # noqa: E402  (Vercel serves `app`)
