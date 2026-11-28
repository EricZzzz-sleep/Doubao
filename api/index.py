"""Vercel entry point (Python serverless function).

Vercel's filesystem is read-only and has no OCR tools, so the databases are built BEFORE deploying
(`bash scripts/deploy_vercel.sh` does that) and copied to /tmp on each cold start. Review decisions made on the
deployed site live in /tmp and reset when the function goes cold: fine for a demo, use a database for production.
"""
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP_OUT = Path("/tmp/tradeready-out")
if not TMP_OUT.exists():
    shutil.copytree(ROOT / "out", TMP_OUT, ignore=shutil.ignore_patterns("cache", ".secret"), dirs_exist_ok=True)
os.environ.setdefault("TR_OUT", str(TMP_OUT))

from tradeready.web.app import app  # noqa: E402  (Vercel looks for `app`)
