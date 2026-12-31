@echo off
rem Queues a CRISPR starter check for every listed condition (about 3200 jobs). Takes about 30 minutes. Safe to stop and run again.
cd /d "%~dp0"
echo Queueing the starter set. Leave this window open until it says queued so far.
.venv\Scripts\python.exe tools\all_conditions.py > all-conditions-run.txt 2>&1
type all-conditions-run.txt
pause
