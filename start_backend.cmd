@echo off
chcp 65001 >nul 2>&1
setlocal

set PORT=55123

rem --- Port cleanup: kill any existing process on port %PORT% ---
for /f "tokens=5" %%a in ('netstat -ano ^| findstr "LISTENING" ^| findstr ":%PORT% "') do (
    if not "%%a"=="0" (
        echo [iconscout-backend] Port %PORT% occupied by PID %%a, killing ...
        taskkill /PID %%a /F >nul 2>&1
        timeout /t 1 /nobreak >nul
    )
)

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
