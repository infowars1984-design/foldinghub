@echo off
cd /d "%~dp0"
echo Re-queueing docking with proper controls, and writing the notes for the summary pages...
.venv\Scripts\python.exe tools\pws_campaign.py --queue --skip-crispr --replace-docking --max-targets 3 > campaign-run.txt 2>&1
type campaign-run.txt
echo.
pause
