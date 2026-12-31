@echo off
cd /d "%~dp0"
set "L=test-installer-log.txt"
set "D=%LOCALAPPDATA%\Programs\FoldingHubHelper"
echo ===== before > %L%
if exist "%D%" (echo already installed, aborting >> %L% & exit /b 1)
echo ===== install (silent, with desktop shortcut + start-at-sign-in) >> %L%
start /wait "" "dist\FoldingHubHelper-Setup.exe" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /TASKS="desktopicon,startup"
echo install exit=%errorlevel% >> %L%
dir /b "%D%" >> %L% 2>&1
echo --- start menu / desktop shortcuts >> %L%
dir /b "%APPDATA%\Microsoft\Windows\Start Menu\Programs" | findstr /i "Folding" >> %L% 2>&1
dir /b "%USERPROFILE%\Desktop" | findstr /i "Folding" >> %L% 2>&1
dir /b "%PUBLIC%\Desktop" | findstr /i "Folding" >> %L% 2>&1
echo --- run key >> %L%
reg query "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v "Folding Hub Helper" >> %L% 2>&1
echo ===== uninstall >> %L%
start /wait "" "%D%\unins000.exe" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART
echo uninstall exit=%errorlevel% >> %L%
timeout /t 3 >nul
if exist "%D%\FoldingHubHelper.exe" (echo FAIL: program file still there >> %L%) else (echo OK: program removed >> %L%)
reg query "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v "Folding Hub Helper" >> %L% 2>&1
echo ===== done >> %L%
