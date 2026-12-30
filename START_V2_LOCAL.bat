@echo off
title LU4 Grey Unified Server (Console Logs)
cd /d "%~dp0v2\backend"
set "PYTHONPATH=%~dp0v2\backend;%~dp0app"
echo Starting LU4 Grey Unified Server at http://127.0.0.1:8000 (no browser auto-open)...
py "%~dp0v2\backend\run_server.pyw"
pause
