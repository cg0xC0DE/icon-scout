@echo off
chcp 65001 >nul 2>&1
setlocal

set PORT=55124

rem --- Port cleanup: kill any existing process on port %PORT% ---
for /f "tokens=5" %%a in ('netstat -ano ^| findstr "LISTENING" ^| findstr ":%PORT% "') do (
    if not "%%a"=="0" (
        echo [iconscout-frontend] Port %PORT% occupied by PID %%a, killing ...
        taskkill /PID %%a /F >nul 2>&1
        timeout /t 1 /nobreak >nul
    )
)

echo [INFO] Starting frontend on http://localhost:%PORT%
echo [INFO] Make sure the backend is running first (start_backend.cmd)
echo [INFO] Press Ctrl+C to stop.
echo.

where npx >nul 2>&1
if %errorlevel% neq 0 (
    echo [INFO] npx not found, using Python http.server...
    python -m http.server %PORT% --directory frontend
) else (
    npx -y http-server frontend -p %PORT% --cors -c-1
)
