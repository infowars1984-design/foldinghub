@echo off
cd /d "%~dp0"
echo Queueing the alt-PAM repeat for every SpCas9 guide check not yet repeated...
.venv\Scripts\python.exe tools\altpam_campaign.py --queue --src ALL --new all-20270101-altpam > altpam-all-run.txt 2>&1
type altpam-all-run.txt
echo.
echo Now the structure jobs (one per listed gene)...
.venv\Scripts\python.exe tools\all_folds.py --queue > all-folds-run.txt 2>&1
type all-folds-run.txt
echo.
pause
