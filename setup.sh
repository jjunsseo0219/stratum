#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

echo ""
echo "============================================"
echo "  Stratum One-Click Setup (macOS / Linux)"
echo "============================================"
echo ""

# 1. Check Node.js / npm
if ! command -v node >/dev/null 2>&1 || ! command -v npm >/dev/null 2>&1; then
  echo "[ERROR] Node.js 20+ and npm are required."
  echo "Install from https://nodejs.org/ and run ./setup.sh again."
  exit 1
fi

# 2. Check Python 3.11+
if ! command -v python3 >/dev/null 2>&1; then
  echo "[ERROR] Python 3.11+ is required."
  echo "Install from https://www.python.org/downloads/ and run ./setup.sh again."
  exit 1
fi

if ! python3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"; then
  echo "[ERROR] Python 3.11+ is required (found $(python3 --version 2>&1))."
  exit 1
fi

echo "[1/4] Creating Python virtual environment (.venv)..."
if [ ! -x ".venv/bin/python" ]; then
  python3 -m venv .venv
else
  echo "      .venv already exists, reusing it."
fi

echo "[2/4] Installing Python dependencies (requirements.txt)..."
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt

echo "[3/4] Installing Node.js dependencies..."
if [ -f "package-lock.json" ]; then
  npm ci
else
  npm install
fi

if [ ! -f ".env" ] && [ -f ".env.example" ]; then
  cp .env.example .env
  echo "      Created .env from .env.example"
fi

echo "[4/4] Building Stratum (npm run build)..."
npm run build

chmod +x start.sh 2>/dev/null || true

echo ""
echo "============================================"
echo "  Setup complete!"
echo "  Run ./start.sh to launch Stratum."
echo "============================================"
echo ""
