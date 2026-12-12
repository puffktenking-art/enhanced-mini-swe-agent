@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0light.ps1" %*
exit /b %ERRORLEVEL%
