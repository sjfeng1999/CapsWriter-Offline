@echo off
setlocal
cd /d "%~dp0"
if not exist "start_server.exe" goto runtime
if not exist "start_client.exe" goto runtime
if not exist "internal" goto runtime
if exist "core\server\engines\llama\bin\ggml-vulkan.dll" goto models
:runtime
echo Downloading the official CapsWriter Windows runtime...
set "BASE=CapsWriter-Offline-20260914.zip"
set "SHA=40a46100e2b221ed487d85aa923a38f8f722090bf1fa86975b701baceafbb6f4"
if exist "%BASE%" goto verify
curl.exe --fail --location --retry 3 --continue-at - -o "%BASE%.partial" "https://github.com/HaujetZhao/CapsWriter-Offline/releases/download/v2.6/%BASE%"
if errorlevel 1 goto failed
move /y "%BASE%.partial" "%BASE%" >nul
:verify
powershell.exe -NoProfile -Command "if ((Get-FileHash -Algorithm SHA256 -LiteralPath $env:BASE).Hash -ne $env:SHA) { exit 1 }"
if errorlevel 1 (
    echo Runtime checksum mismatch. Move the invalid ZIP elsewhere and try again.
    goto failed
)
tar.exe -xf "%BASE%" --strip-components 1 CapsWriter-Offline/internal CapsWriter-Offline/core/server/engines/llama/bin CapsWriter-Offline/start_client.exe CapsWriter-Offline/start_server.exe
if errorlevel 1 goto failed
:models
call download-models.cmd %*
exit /b %ERRORLEVEL%
:failed
echo Setup incomplete. Close running copies and rerun setup-windows.cmd.
pause
exit /b 1
