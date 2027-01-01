@echo off
rem Ranks the alt-PAM batch (whatever has finished) and saves pws-ranked-guides-altpam.csv here.
cd /d "%~dp0"
.venv\Scripts\python.exe tools\altpam_campaign.py --analyze > altpam-analyze-result.txt 2>&1
type altpam-analyze-result.txt
timeout /t 5 >nul
