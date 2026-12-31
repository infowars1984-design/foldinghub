@echo off
rem Rebuilds the Windows programs with the public site address already filled in.
set "SITE_URL=https://foldinghub.org"
set "NOPAUSE=1"
cd /d "%~dp0"
call build-windows.bat > rebuild-log.txt 2>&1
