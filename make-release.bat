@echo off
rem After a build: writes release\latest.json (version + fingerprints) and puts the new programs where the site serves them.
cd /d "%~dp0"
.venv\Scripts\python.exe tools\make_release.py --notes "%~1" > make-release-result.txt 2>&1
type make-release-result.txt
timeout /t 5 >nul
