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

echo "[1/5] Cleaning previous build..."
rm -rf build dist claude-telegram-bot.spec
echo "Done."
echo

echo "[2/5] Checking build environment..."
if command -v poetry >/dev/null 2>&1; then
  RUNNER="poetry run"
  if ! poetry run python -c "import PyInstaller" >/dev/null 2>&1; then
    echo "Installing pyinstaller via Poetry..."
    poetry add --dev "pyinstaller@^6.19.0" --python ">=3.11,<3.15"
  else
    echo "PyInstaller already installed (Poetry env)."
  fi
else
  echo "Poetry not found, fallback to system Python."
  RUNNER=""

  if ! python3 -c "import PyInstaller" >/dev/null 2>&1; then
    echo "Installing pyinstaller via pip..."
    python3 -m pip install --user "pyinstaller>=6.19.0,<7"
  else
    echo "PyInstaller already installed (system Python)."
  fi
fi
echo

echo "[3/5] Building with PyInstaller..."
if [[ -n "${RUNNER}" ]]; then
  ${RUNNER} pyinstaller \
    --name claude-telegram-bot \
    --add-data "src:src" \
    src/main.py \
    --onefile \
    --clean
else
  python3 -m PyInstaller \
    --name claude-telegram-bot \
    --add-data "src:src" \
    src/main.py \
    --onefile \
    --clean
fi
echo "Done."
echo

echo "[4/5] Verifying output..."
if [[ -f "dist/claude-telegram-bot" ]]; then
  SIZE=$(stat -c%s "dist/claude-telegram-bot")
  echo "SUCCESS: Binary created at dist/claude-telegram-bot"
  echo "Size: ${SIZE} bytes"
else
  echo "ERROR: Binary not found!"
  exit 1
fi
echo

echo "[5/5] Copying to project root..."
cp -f "dist/claude-telegram-bot" "telegram-bot"
echo "Copy complete."
echo

echo "============================================"
echo " Build complete!"
echo " Binary: ./telegram-bot"
echo "============================================"