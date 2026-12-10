@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -File "deploy\start-retail.ps1" %*
exit /b %ERRORLEVEL%
