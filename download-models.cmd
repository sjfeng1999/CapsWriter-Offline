@echo off
setlocal
cd /d "%~dp0"
if not exist "start_server.exe" (
    echo Please run setup-windows.cmd first.
    exit /b 1
)
start_server.exe --download-models %*
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" echo Download incomplete. Run this command again to resume.
if "%~1"=="" pause
exit /b %RESULT%
