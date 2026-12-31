@echo off
rem Installs Inno Setup (free installer builder) if needed, then builds dist\FoldingHubHelper-Setup.exe
cd /d "%~dp0"
set "LOG=build-installer-log.txt"
echo Started %date% %time% > %LOG%
set "ISCC="
for %%p in ("%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" "%ProgramFiles%\Inno Setup 6\ISCC.exe") do if exist %%p set "ISCC=%%~p"
if not defined ISCC (
  echo Installing Inno Setup with winget... >> %LOG%
  winget install -e --id JRSoftware.InnoSetup --scope user --silent --accept-package-agreements --accept-source-agreements >> %LOG% 2>&1
  for %%p in ("%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" "%ProgramFiles%\Inno Setup 6\ISCC.exe") do if exist %%p set "ISCC=%%~p"
)
if not defined ISCC (
  echo FAILED: Inno Setup was not found after install. >> %LOG%
  echo Inno Setup could not be installed. See %LOG%
  timeout /t 10 >nul
  exit /b 1
)
echo Using %ISCC% >> %LOG%
"%ISCC%" packaging\installer.iss >> %LOG% 2>&1
echo Finished %date% %time% exit=%errorlevel% >> %LOG%
echo Done. See %LOG%
timeout /t 5 >nul
