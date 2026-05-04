#!/usr/bin/env bash
set -euo pipefail

echo "============================================"
echo " Claude Code Telegram Bot - Build Script"
echo "============================================"
echo

if [[ ! -f "pyproject.toml" ]]; then
  echo "ERROR: pyproject.toml not found. Run from project root."
  exit 1
fi

if ! command -v python3.11 >/dev/null 2>&1; then
  echo "ERROR: python3.11 not found. This project requires Python >= 3.11."
  exit 1
fi

USE_POETRY="false"
if command -v poetry >/dev/null 2>&1; then
  USE_POETRY="true"
fi

echo "[1/6] Cleaning previous build..."
rm -rf build dist claude-telegram-bot.spec .venv-build
rm -f telegram-bot
echo "Done."
echo

if [[ "${USE_POETRY}" == "true" ]]; then
  echo "[2/6] Recreating Poetry environment with Python 3.11..."
  poetry env remove --all >/dev/null 2>&1 || true
  poetry env use python3.11
  echo "Done."
  echo

  echo "[3/6] Installing project dependencies..."
  poetry install --no-interaction
  echo "Done."
  echo

  echo "[4/6] Ensuring pyinstaller is available..."
  if ! poetry run python -c "import PyInstaller" >/dev/null 2>&1; then
    poetry add --dev "pyinstaller@^6.19.0" --python ">=3.11,<3.15"
  fi
  echo "Done."
  echo

  echo "[5/6] Building with PyInstaller..."
  poetry run pyinstaller \
    --name claude-telegram-bot \
    --add-data "src:src" \
    src/main.py \
    --onefile \
    --clean
else
  echo "[2/6] Creating local virtualenv with Python 3.11..."
  python3.11 -m venv .venv-build
  # shellcheck disable=SC1091
  source .venv-build/bin/activate
  echo "Done."
  echo

  echo "[3/6] Installing build/runtime dependencies..."
  python -m pip install --upgrade pip
  python -m pip install .
  echo "Done."
  echo

  echo "[4/6] Installing pyinstaller..."
  python -m pip install "pyinstaller>=6.19.0,<7"
  echo "Done."
  echo

  echo "[5/6] Building with PyInstaller..."
  pyinstaller \
    --name claude-telegram-bot \
    --add-data "src:src" \
    src/main.py \
    --onefile \
    --clean
fi

echo "Done."
echo

echo "[6/6] Verifying output..."
if [[ -f "dist/claude-telegram-bot" ]]; then
  SIZE=$(stat -c%s "dist/claude-telegram-bot")
  cp -f "dist/claude-telegram-bot" "telegram-bot"
  echo "SUCCESS: Binary created at ./telegram-bot"
  echo "Size: ${SIZE} bytes"
else
  echo "ERROR: Binary not found!"
  exit 1
fi
echo

echo "============================================"
echo " Build complete!"
echo " Binary: ./telegram-bot"
echo "============================================"