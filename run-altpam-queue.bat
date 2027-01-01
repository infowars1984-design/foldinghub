@echo off
rem Repeats the finished PWS CRISPR guides with the weaker NAG and NGA PAMs counted. Only updated helpers will run these jobs.
cd /d "%~dp0"
.venv\Scripts\python.exe tools\altpam_campaign.py --queue > altpam-queue-run.txt 2>&1
type altpam-queue-run.txt
echo.
pause
