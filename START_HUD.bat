@echo off
title LU4 Grey HUD ^& Sync Server
set "PY_GUI=pyw"
where pyw >nul 2>&1 || (
    where pythonw >nul 2>&1 && set "PY_GUI=pythonw" || set "PY_GUI=py"
)
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*app\server.py*' -or $_.CommandLine -like '*app/server.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>&1
start "" /B %PY_GUI% "%~dp0app\server.py"
ping -n 2 127.0.0.1 >nul
start "" /B %PY_GUI% "%~dp0app\lu4_hud_overlay.py"
exit /b 0
