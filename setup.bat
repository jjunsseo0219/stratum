@echo off
chcp 65001 >nul
setlocal EnableExtensions

echo.
echo ============================================
echo   Stratum One-Click Setup (Windows)
echo ============================================
echo.

cd /d "%~dp0"

REM 1. Check Node.js / npm
where node >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Node.js not found.
    echo Please install Node.js 20+ from https://nodejs.org/ and run setup.bat again.
    pause
    exit /b 1
)
where npm >nul 2>&1
if errorlevel 1 (
    echo [ERROR] npm not found.
    echo Please reinstall Node.js 20+ from https://nodejs.org/ and run setup.bat again.
    pause
    exit /b 1
)

REM 2. Check Python (prefer py -3, fallback to python)
set "SYS_PYTHON="
where py >nul 2>&1
if not errorlevel 1 (
    py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
    if not errorlevel 1 set "SYS_PYTHON=py -3"
)
if not defined SYS_PYTHON (
    where python >nul 2>&1
    if not errorlevel 1 (
        python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
        if not errorlevel 1 set "SYS_PYTHON=python"
    )
)
if not defined SYS_PYTHON (
    echo [ERROR] Python 3.11+ not found.
    echo Please install Python 3.11+ from https://www.python.org/downloads/
    echo (Check "Add Python to PATH" during installation.)
    pause
    exit /b 1
)

echo [1/4] Creating Python virtual environment (.venv)...
if not exist ".venv\Scripts\python.exe" (
    %SYS_PYTHON% -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create .venv.
        pause
        exit /b 1
    )
) else (
    echo       .venv already exists, reusing it.
)

echo [2/4] Installing Python dependencies (requirements.txt)...
".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 (
    echo [ERROR] Failed to upgrade pip.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Failed to install Python dependencies.
    pause
    exit /b 1
)

echo [3/4] Installing Node.js dependencies (npm ci)...
if exist "package-lock.json" (
    call npm ci
) else (
    call npm install
)
if errorlevel 1 (
    echo [ERROR] Failed to install Node.js dependencies.
    pause
    exit /b 1
)

if not exist ".env" (
    if exist ".env.example" (
        copy /Y ".env.example" ".env" >nul
        echo       Created .env from .env.example
    )
)

echo [4/4] Building Stratum (npm run build)...
call npm run build
if errorlevel 1 (
    echo [ERROR] Build failed.
    pause
    exit /b 1
)

echo.
echo ============================================
echo   Setup complete!
echo   Double-click "start.bat" to launch Stratum.
echo ============================================
echo.
pause
exit /b 0
