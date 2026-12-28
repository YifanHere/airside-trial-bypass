@echo off
setlocal
pwsh -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0Setup-AirsideBypass.ps1" %*
if errorlevel 1 pause
endlocal
