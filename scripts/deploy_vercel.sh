#!/usr/bin/env bash
# Build the databases locally, then deploy to Vercel.
#   bash scripts/deploy_vercel.sh            (preview)   ·   bash scripts/deploy_vercel.sh --prod
# First time: npm i -g vercel && vercel login
# Set these in Vercel → Project → Settings → Environment Variables (never in files):
#   TR_SECRET            long random string (sessions)
#   TR_ADMIN_PASSWORD    admin login password (default admin-demo)
#   TR_CLIENT_PASSWORD   client logins password (default client-demo)
#   TR_LLM_BASE_URL, TR_LLM_API_KEY, TR_LLM_MODEL   optional AI features
set -euo pipefail
cd "$(dirname "$0")/.."
source .venv/bin/activate 2>/dev/null || true
python examples/make_lakeshore.py >/dev/null
AI=""; [ -f .env ] && AI="--ai"
python -m tradeready.pipeline --data examples/lakeshore_fabrication $AI
[ -d data/Avonbrook ] && python -m tradeready.pipeline --data data/Avonbrook $AI
# make the company paths relative so they resolve inside the Vercel function
python - <<'PY'
import json, os, pathlib
p = pathlib.Path("out/companies.json"); root = pathlib.Path.cwd()
c = json.loads(p.read_text())
for v in c.values():
    if os.path.isabs(v["data"]):
        v["data"] = os.path.relpath(v["data"], root)
p.write_text(json.dumps(c, indent=2, ensure_ascii=False))
PY
command -v vercel >/dev/null || npm i -g vercel
vercel deploy "$@"
