#!/usr/bin/env bash
# Copy the company databases you built into deploy/db/ and deploy. No OCR or build tools needed on Vercel.
#   bash scripts/deploy_vercel.sh --prod
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p deploy/db
cp out/*.sqlite deploy/db/ 2>/dev/null || true
mkdir -p deploy/llm && cp out/cache/llm/*.json deploy/llm/ 2>/dev/null || true   # prepared AI answers (never on GitHub)
ls -1 deploy/db
command -v vercel >/dev/null || npm i -g vercel
vercel deploy "$@"
