@echo off
rem Ranks the finished Prader-Willi / Schaaf-Yang CRISPR jobs now (partial results) and saves pws-ranked-guides.csv here.
cd /d "%~dp0"
for /f "usebackq tokens=1,* delims==" %%a in (".env") do set "%%a=%%b"
.venv\Scripts\python.exe analyze_now.py > analyze-result.txt 2>&1
type analyze-result.txt
timeout /t 5 >nul
