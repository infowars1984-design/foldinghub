@echo off
set NOPAUSE=1
set SITE_URL=http://localhost:8000
call "%~dp0run-tests.bat" > "%~dp0run-tests-console.txt" 2>&1
call "%~dp0build-windows.bat" > "%~dp0build-log.txt" 2>&1
echo done > "%~dp0ALL-DONE.txt"
