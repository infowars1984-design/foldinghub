@echo off
rem Runs the Folding Hub test suites on this Windows PC and writes the results to test-log.txt next to this file.
rem Run start-server.bat once first (it creates the Python environment these tests use). Takes about 5 to 10 minutes.
setlocal
cd /d "%~dp0..\source"
set "SRC=%CD%"
set "PYX=%SRC%\.venv\Scripts\python.exe"
if not exist "%PYX%" goto noenv
set "LOG=%~dp0test-log.txt"
> "%LOG%" echo Folding Hub tests on Windows, started %DATE% %TIME%
>> "%LOG%" "%PYX%" --version
echo Installing test packages...
"%PYX%" -m pip install -q httpx numpy pyyaml requests psutil >> "%LOG%" 2>&1
"%PYX%" -m pip install -q rdkit meeko gemmi scipy >> "%LOG%" 2>&1
set "T=%TEMP%\hub-tests"
if not exist "%~dp0test-out" mkdir "%~dp0test-out"
if exist "%T%" rmdir /s /q "%T%"
xcopy /e /i /q "%~dp0..\tests" "%T%" >nul
set "PROJ=%SRC:\=/%"
powershell -NoProfile -Command "Get-ChildItem '%T%' -Filter *.py | ForEach-Object { (Get-Content $_.FullName -Raw) -replace 'PROJECT','%PROJ%' | Set-Content $_.FullName -NoNewline }"
set "TESTPACK=%T%"
for %%t in (test_hub test_dl test_ds test_pts test_chain test_work test_scan test_new test_val test_vina) do call :one %%t
>> "%LOG%" echo Finished %DATE% %TIME%
echo Finished. Results are in %LOG%
if not defined NOPAUSE pause
exit /b 0
:one
echo Running %1 ...
>> "%LOG%" echo ===== %1
"%PYX%" "%T%\%1.py" > "%T%\%1.out" 2>&1
copy /y "%T%\%1.out" "%~dp0test-out\%1.txt" >nul
findstr /i /c:"passed" /c:"FAIL" /c:"Error" /c:"Traceback" "%T%\%1.out" >> "%LOG%"
exit /b 0
:noenv
echo Run start-server.bat once first so the Python environment exists.
if not defined NOPAUSE pause
exit /b 1
