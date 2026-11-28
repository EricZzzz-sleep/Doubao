#!/usr/bin/env bash
# One-command local setup + run (macOS or Linux).
#   bash scripts/run_local.sh [path/to/fabieworks.zip]
# Optional: TR_LLM_API_KEY=sk-... bash scripts/run_local.sh   (writes .env for the AI features)
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd)"
echo "==> TradeReady in $ROOT"

PY="$(command -v python3.12 || command -v python3.11 || command -v python3)"
[ -d .venv ] || "$PY" -m venv .venv
source .venv/bin/activate
pip install -q --upgrade pip
pip install -q -r requirements.txt

if command -v brew >/dev/null 2>&1; then
  for t in poppler tesseract tesseract-lang; do brew list "$t" >/dev/null 2>&1 || brew install -q "$t" || true; done
else
  command -v pdftotext >/dev/null || echo "   (poppler not found: using pypdf for PDFs)"
  command -v tesseract >/dev/null || echo "   (tesseract not found: scanned pages/photos will not be OCR'd)"
fi

# AI key -> .env (never committed)
if [ -n "${TR_LLM_API_KEY:-}" ] && [ ! -f .env ]; then
  printf 'TR_LLM_BASE_URL=%s\nTR_LLM_API_KEY=%s\nTR_LLM_MODEL=%s\n' \
    "${TR_LLM_BASE_URL:-https://ai.spuric.com/v1}" "$TR_LLM_API_KEY" "${TR_LLM_MODEL:-spur-glm-5-3}" > .env
  chmod 600 .env
fi

# Sponsor data room (optional): unzip into data/
ZIP="${1:-}"
if [ -z "$ZIP" ]; then
  ZIP="$(ls -t "$HOME"/Downloads/*abie*orks*.zip "$HOME"/Downloads/*vonbrook*.zip 2>/dev/null | head -1 || true)"
fi
if [ ! -d data/Avonbrook ] && [ -n "$ZIP" ] && [ -f "$ZIP" ]; then
  echo "==> unzipping $ZIP"
  mkdir -p data && unzip -q -o "$ZIP" -d data
fi

python examples/make_lakeshore.py >/dev/null
# Fast build first (rules only, ~1 min incl. OCR) so the site is up right away
python -m tradeready.pipeline --data examples/lakeshore_fabrication
DATA="examples/lakeshore_fabrication"
if [ -d data/Avonbrook ]; then
  python -m tradeready.pipeline --data data/Avonbrook
  DATA="data/Avonbrook"
fi
# AI crawl runs in the background and fills in summaries/AI facts as it finishes (cached afterwards)
if [ -f .env ]; then
  mkdir -p out
  ( python -m tradeready.pipeline --data examples/lakeshore_fabrication --ai >/dev/null 2>&1
    [ -d data/Avonbrook ] && python -m tradeready.pipeline --data data/Avonbrook --ai > out/ai_crawl.log 2>&1 ) &
  echo "==> AI crawl running in the background (log: out/ai_crawl.log); refresh the page when it finishes"
fi

PORT="${PORT:-8000}"
echo "==> open http://localhost:$PORT   (company: $DATA)"
( sleep 2; command -v open >/dev/null && open "http://localhost:$PORT" ) &
TR_DATA="$DATA" exec python -m uvicorn tradeready.web.app:app --port "$PORT"
