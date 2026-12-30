@echo off
title LU4 Grey Unified Server
cd /d "%~dp0v2\backend"
set "PYTHONPATH=%~dp0v2\backend;%~dp0app"
set "PY_GUI=pyw"
where pyw >nul 2>&1 || set "PY_GUI=py"
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*run_server.pyw*' -or $_.CommandLine -like '*app\server.py*' -or $_.CommandLine -like '*app/server.py*' -or $_.CommandLine -like '*uvicorn*app.main:app*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>&1
start "" %PY_GUI% "%~dp0v2\backend\run_server.pyw" --open
exit /b 0
