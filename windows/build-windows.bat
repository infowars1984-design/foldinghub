@echo off
rem Builds the Windows programs on a Windows PC: FoldingHubServer.exe, FoldingHubHelper.exe and the installer FoldingHubHelper-Setup.exe.
rem Double-click this file from inside the unzipped project folder. It needs internet and takes about 5 to 10 minutes.
setlocal
cd /d "%~dp0..\source"

where py >nul 2>nul
if errorlevel 1 goto nopy

if not defined SITE_URL set /p SITE_URL=Public site address, for example https://hub.example.org (press Enter to skip): 

echo.
echo == Creating a private build environment
py -3 -m venv build-venv
if errorlevel 1 goto fail
build-venv\Scripts\python.exe -m pip install -q --upgrade pip
build-venv\Scripts\python.exe -m pip install -q pyinstaller -r server\requirements.txt requests psutil pyyaml
if errorlevel 1 goto fail

echo.
echo == Building the programs (this is the slow part)
build-venv\Scripts\python.exe packaging\build_local.py
if errorlevel 1 goto fail

echo.
set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if exist "%ISCC%" goto inno
set "ISCC=%LocalAppData%\Programs\Inno Setup 6\ISCC.exe"
if exist "%ISCC%" goto inno
echo The installer step was skipped because Inno Setup is not installed.
echo To get it: winget install -e --id JRSoftware.InnoSetup   then run this file again.
goto done
:inno
echo == Making the installer
"%ISCC%" packaging\installer.iss
if errorlevel 1 goto fail
:done
echo.
echo == Finished. The programs are in the dist folder:
dir /b dist
echo Copy them into the "downloads" folder on your server and they appear on the Downloads page.
if not defined NOPAUSE pause
exit /b 0

:nopy
echo Python 3 is needed. Install it with this command, then run this file again:
echo   winget install -e --id Python.Python.3.12
if not defined NOPAUSE pause
exit /b 1

:fail
echo.
echo Something went wrong. Copy the messages above and send them to whoever is helping you.
if not defined NOPAUSE pause
exit /b 1
