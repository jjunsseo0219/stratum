#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if [ ! -d "node_modules/electron" ]; then
  echo "[INFO] Dependencies are not installed yet. Please run ./setup.sh first."
  exit 1
fi

if [ -z "${STRATUM_PYTHON:-}" ]; then
  if [ -x ".venv/bin/python" ]; then
    export STRATUM_PYTHON="$(pwd)/.venv/bin/python"
  else
    echo "[INFO] Python virtual environment (.venv) not found. Please run ./setup.sh first."
    exit 1
  fi
fi

if [ ! -f "dist/index.html" ]; then
  echo "[INFO] Build output missing. Running npm run build..."
  npm run build
elif [ ! -f "dist-electron/main.js" ]; then
  echo "[INFO] Electron build output missing. Running npm run build:electron..."
  npm run build:electron
fi

echo "Starting Stratum..."
exec npx electron .
