@echo off
rem End-to-end test: starts a private server and two workers on this PC, runs one real CRISPR job on chromosome 21
rem (downloads about 12 MB once), and checks it finishes. Results go to e2e-log.txt. Takes a few minutes.
setlocal
cd /d "%~dp0..\source"
set "PYX=%CD%\.venv\Scripts\python.exe"
if not exist "%PYX%" goto noenv
set "LOG=%~dp0e2e-log.txt"
> "%LOG%" echo E2E started %DATE% %TIME%
"%PYX%" "%~dp0..\tests\e2e_worker.py" --project "%CD%" >> "%LOG%" 2>&1
>> "%LOG%" echo E2E finished %DATE% %TIME%
echo Finished. Results are in %LOG%
if not defined NOPAUSE pause
exit /b 0
:noenv
echo Run start-server.bat once first so the Python environment exists.
if not defined NOPAUSE pause
exit /b 1
