#!/bin/bash
set -e
cd "$(dirname "$0")"
[ -x venv/bin/python ] || python3 -m venv venv
source venv/bin/activate
pip install -q --disable-pip-version-check -r requirements.txt
pip install -q --disable-pip-version-check -r requirements-ocr.txt \
  || echo " OCR not installed: typed plates and cleansing still work; image search needs it."
[ -f .env ] || { echo "No .env found; copying .env.example"; cp .env.example .env; }
export IIA_MATCHER_MODE=${IIA_MATCHER_MODE:-lexical}
echo "========================================================="
echo " MoT mediator   http://localhost:8000"
echo " Matcher mode: $IIA_MATCHER_MODE"
echo "========================================================="
exec python -m uvicorn main:app --port 8000
