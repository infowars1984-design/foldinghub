@echo off
rem Stops the Folding Hub server (the program listening on port 8000) and starts it again in a new window.
cd /d "%~dp0"
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":8000" ^| findstr "LISTENING"') do taskkill /PID %%a /F >nul 2>&1
timeout /t 3 /nobreak >nul
start "Folding Hub server" cmd /c start-server.bat
