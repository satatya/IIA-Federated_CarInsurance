@echo off
setlocal
cd /d "%~dp0"

if "%NODE_NAME%"=="" set NODE_NAME=rto
if "%PORT%"=="" set PORT=8001
if "%TUNNEL%"=="" set TUNNEL=1

if not exist "%NODE_NAME%.db" goto :nodb

if not exist venv\Scripts\python.exe python -m venv venv
call venv\Scripts\activate
pip install -q --disable-pip-version-check -r requirements.txt

echo =========================================================
echo  %NODE_NAME% agency node
echo =========================================================
if "%NODE_TOKEN%"=="" echo  NOTE: NODE_TOKEN is not set, so the node is read-only.
echo  Dashboard:  http://localhost:%PORT%/
echo  Do not open http://0.0.0.0:%PORT% - browsers reject that address.

if "%TUNNEL%"=="0" goto :serve
rem 127.0.0.1, not localhost: on Windows ssh resolves localhost to IPv6,
rem the node listens on IPv4, and every tunnelled request then disconnects.
start "Tunnel - %NODE_NAME% node" cmd /k ssh -o StrictHostKeyChecking=accept-new -o ServerAliveInterval=30 -p 443 -R0:127.0.0.1:%PORT% a.pinggy.io
echo.
echo  A second window opened with the tunnel.
echo  If it asks for a password, click into it and press Enter.
echo  Copy the https URL it prints, then check it from a third terminal:
echo     python smoke_test.py https://YOUR-URL YOUR-TOKEN
echo  The free tunnel lasts 60 minutes; rerun this script for a new one.

:serve
echo =========================================================
echo  Starting on port %PORT%. Press Ctrl+C to stop.
echo.
python -m uvicorn node_api:app --host 0.0.0.0 --port %PORT%
goto :eof

:nodb
echo %NODE_NAME%.db not found in %CD%
echo Copy the database from your node bundle into this folder, then rerun.
pause
exit /b 1
