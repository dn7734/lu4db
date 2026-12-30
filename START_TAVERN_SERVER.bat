@echo off
title LU4 Black Tavern ^& Market Sync Server
set "PY_GUI=pyw"
where pyw >nul 2>&1 || (
    where pythonw >nul 2>&1 && set "PY_GUI=pythonw" || set "PY_GUI=py"
)
start "" /B %PY_GUI% "%~dp0app\server.py"
ping -n 2 127.0.0.1 >nul
start "" "http://127.0.0.1:5000"
exit /b 0
