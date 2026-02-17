@echo off
chcp 65001 >nul 2>&1

echo [INFO] Starting frontend on http://localhost:55124
echo [INFO] Make sure the backend is running first (start_backend.cmd)
echo [INFO] Press Ctrl+C to stop.
echo.

where npx >nul 2>&1
if %errorlevel% neq 0 (
    echo [INFO] npx not found, using Python http.server...
    start "" http://localhost:55124
    python -m http.server 55124 --directory frontend
) else (
    start "" http://localhost:55124
    npx -y http-server frontend -p 55124 --cors -c-1
)
