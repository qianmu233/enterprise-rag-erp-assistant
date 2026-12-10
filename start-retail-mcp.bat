@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0deploy\start-retail-mcp.ps1" %*
exit /b %ERRORLEVEL%
