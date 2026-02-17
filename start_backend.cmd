@echo off
chcp 65001 >nul 2>&1
setlocal

echo [INFO] Starting IconScout backend...

if not exist "backend\venv\Scripts\python.exe" (
    echo [ERROR] venv not found. Please run init.cmd first.
    pause
    exit /b 1
)

echo [INFO] Backend API running at http://localhost:55123
echo [INFO] Frontend served at http://localhost:55124
echo [INFO] Press Ctrl+C to stop.
echo.

backend\venv\Scripts\python.exe backend\app.py
