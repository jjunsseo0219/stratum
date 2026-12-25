@echo off
chcp 65001 >nul
setlocal EnableExtensions

cd /d "%~dp0"

if not exist "node_modules\electron\dist\electron.exe" (
    echo [INFO] Dependencies are not installed yet.
    echo Please run "setup.bat" first.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    if not defined STRATUM_PYTHON (
        echo [INFO] Python virtual environment ^(.venv^) not found.
        echo Please run "setup.bat" first.
        pause
        exit /b 1
    )
) else (
    if not defined STRATUM_PYTHON set "STRATUM_PYTHON=%~dp0.venv\Scripts\python.exe"
)

if not exist "dist\index.html" (
    echo [INFO] Build output missing. Running npm run build...
    call npm run build
    if errorlevel 1 (
        echo [ERROR] Build failed.
        pause
        exit /b 1
    )
)
if not exist "dist-electron\main.js" (
    echo [INFO] Electron build output missing. Running npm run build:electron...
    call npm run build:electron
    if errorlevel 1 (
        echo [ERROR] Electron build failed.
        pause
        exit /b 1
    )
)

echo Starting Stratum...
call npx electron .
if errorlevel 1 (
    echo [ERROR] Stratum exited with an error.
    pause
    exit /b 1
)
exit /b 0
