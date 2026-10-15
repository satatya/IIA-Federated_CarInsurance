@echo off
setlocal
cd /d "%~dp0"
if not exist venv\Scripts\python.exe python -m venv venv
call venv\Scripts\activate
pip install -q --disable-pip-version-check -r requirements.txt
pip install -q --disable-pip-version-check -r requirements-ocr.txt || echo  OCR not installed: typed plates and cleansing still work; image search needs it.
if not exist .env (
  echo No .env found. Copying .env.example - edit it with your teammates' URLs.
  copy .env.example .env >nul
)
if "%IIA_MATCHER_MODE%"=="" set IIA_MATCHER_MODE=lexical
echo =========================================================
echo  MoT mediator   http://localhost:8000
echo  Matcher mode: %IIA_MATCHER_MODE%
echo =========================================================
python -m uvicorn main:app --port 8000
