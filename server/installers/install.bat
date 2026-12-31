@echo off
rem Folding Hub volunteer setup for Windows. Read it first: it is short and does only what the comments say.
setlocal
set "SERVER=__SERVER__"
set "SYNDROME=__SYNDROME__"
rem the condition chosen on the Downloads page, or empty for any
set "WORK=__WORK__"
rem auto (whatever this computer can do), boltz, crispr or vina; the last two need no graphics card
set "DIR=%USERPROFILE%\FoldingHub"
set "PY="
where py >nul 2>nul
if errorlevel 1 goto nolauncher
rem Prefer a Python version that the science packages (docking, Boltz) are built for.
for %%v in (3.12 3.13 3.11) do call :trypy %%v
if "%PY%"=="" set "PY=py -3"
:nolauncher
if "%PY%"=="" (
  where python >nul 2>nul
  if not errorlevel 1 set "PY=python"
)
if "%PY%"=="" goto nopy
for /f %%m in ('%PY% -c "import sys;print(sys.version_info[1])"') do set "PYMINOR=%%m"
if %PYMINOR% GEQ 14 echo NOTE: this is a very new Python. Some packages used for drug docking may not be available for it yet; those jobs will be skipped. Python 3.12 works best: winget install -e --id Python.Python.3.12
goto pyok
:trypy
if not "%PY%"=="" exit /b 0
py -%1 --version >nul 2>nul
if not errorlevel 1 set "PY=py -%1"
exit /b 0
:pyok

echo.
echo == Creating a private Python environment in %DIR%
if not exist "%DIR%" mkdir "%DIR%"
%PY% -m venv "%DIR%\venv"
if errorlevel 1 goto fail
"%DIR%\venv\Scripts\python.exe" -m pip install -q --upgrade pip
"%DIR%\venv\Scripts\python.exe" -m pip install -q requests psutil pyyaml numpy
if errorlevel 1 goto fail

echo.
echo == Downloading the worker script from %SERVER% (open %DIR%\worker.py to read it)
powershell -NoProfile -Command "Invoke-WebRequest -UseBasicParsing '%SERVER%/get/worker.py' -OutFile '%DIR%\worker.py'"
if errorlevel 1 goto fail

echo.
echo == Checking your computer
"%DIR%\venv\Scripts\python.exe" "%DIR%\worker.py" --scan
if errorlevel 3 goto tierc
:afterscan
if /i "%WORK%"=="auto" goto dockpkgs
if /i "%WORK%"=="vina" goto dockpkgs
goto afterdock
:dockpkgs
echo.
echo == Installing the drug docking helpers (about 150 MB)
"%DIR%\venv\Scripts\python.exe" -m pip install -q rdkit meeko gemmi scipy
if errorlevel 1 echo Drug docking helpers could not be installed here; this computer will skip docking jobs.
:afterdock
if /i "%WORK%"=="crispr" goto skipboltz
if /i "%WORK%"=="vina" goto skipboltz
if defined LIGHTONLY goto skipboltz

echo.
echo == Installing Boltz and PyTorch with GPU support (large download, 5 to 15 minutes)
"%DIR%\venv\Scripts\python.exe" -m pip install -q torch --index-url https://download.pytorch.org/whl/cu128
if errorlevel 1 goto fail
"%DIR%\venv\Scripts\python.exe" -m pip install -q boltz
if errorlevel 1 goto fail
:skipboltz

> "%DIR%\run.bat" echo @echo off
>> "%DIR%\run.bat" echo rem Start helping. Options: --hours 22-7 (night only), --syndrome "Prader-Willi syndrome" (one condition)
if defined SYNDROME goto writesyn
>> "%DIR%\run.bat" echo "%DIR%\venv\Scripts\python.exe" "%DIR%\worker.py" --server "%SERVER%" --work %WORK% %%*
goto wrote
:writesyn
>> "%DIR%\run.bat" echo "%DIR%\venv\Scripts\python.exe" "%DIR%\worker.py" --server "%SERVER%" --work %WORK% --syndrome "%SYNDROME%" %%*
:wrote

echo.
echo == Done. To start now and any time later, double-click %DIR%\run.bat
echo Stop with Ctrl+C. To remove everything, delete the folder %DIR%.
call "%DIR%\run.bat"
goto end

:tierc
if /i "%WORK%"=="boltz" goto nostructure
echo.
echo No graphics card for protein jobs here, so this computer will do the jobs that need none: CRISPR checks and drug docking. No big download is needed.
set "LIGHTONLY=1"
goto afterscan

:nostructure
echo.
echo This computer cannot run our protein structure jobs. You can still help with Folding@home:
echo   https://foldingathome.org/start-folding/
echo Or run this setup again and choose CRISPR checks or drug docking, which need no graphics card.
goto end

:nopy
echo.
echo Python 3 is needed. Install it with this command, then run this file again:
echo   winget install -e --id Python.Python.3.12
echo Or download it from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
goto end

:fail
echo.
echo Something went wrong. Copy the messages above and send them to the site owner.

:end
pause
