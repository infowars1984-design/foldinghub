@echo off
rem One-step server start for Windows. First run: sets everything up and makes an admin token.
cd /d "%~dp0..\source"
set "PY="
where py >nul 2>nul
if not errorlevel 1 set "PY=py -3"
if "%PY%"=="" (
  where python >nul 2>nul
  if not errorlevel 1 set "PY=python"
)
if "%PY%"=="" (
  echo Install Python 3 first: winget install -e --id Python.Python.3.12
  pause
  exit /b 1
)
if not exist .venv %PY% -m venv .venv
.venv\Scripts\python.exe -m pip install -q -r server\requirements.txt
if not exist .env (
  .venv\Scripts\python.exe -c "import secrets;print('ADMIN_TOKEN='+secrets.token_urlsafe(24))" > .env
  >> .env echo REPLICAS=2
  echo Created .env with a new admin token. Keep this file private.
)
for /f "usebackq tokens=1,* delims==" %%a in (".env") do set "%%a=%%b"
if not defined DATA_DIR goto datadone
if not exist "%DATA_DIR%" mkdir "%DATA_DIR%"
if not exist "%DATA_DIR%\downloads" mkdir "%DATA_DIR%\downloads"
set "DB=%DATA_DIR%\jobs.db"
set "RESULTS=%DATA_DIR%\results"
set "DOWNLOADS_DIR=%DATA_DIR%\downloads"
echo Data folder is set in .env
:datadone
echo Site: http://localhost:8000   (admin token is in .env)
echo Set PUBLIC_URL=https://your-site in .env once it is reachable from outside.
cd server
..\.venv\Scripts\python.exe -m uvicorn app:app --host 0.0.0.0 --port 8000
pause
