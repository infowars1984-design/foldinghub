@echo off
rem Downloads the list of approved drugs from ChEMBL and stores it on the server (about a minute). The server must be running.
cd /d "%~dp0"
for /f "usebackq tokens=1,* delims==" %%a in (".env") do set "%%a=%%b"
.venv\Scripts\python.exe refresh_drugs.py > refresh-drugs-result.txt 2>&1
type refresh-drugs-result.txt
pause
