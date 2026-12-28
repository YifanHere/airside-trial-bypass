@echo off
setlocal
pwsh -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0Start-AirsideBypass.ps1" -ServerOnly %*
if errorlevel 1 pause
endlocal
