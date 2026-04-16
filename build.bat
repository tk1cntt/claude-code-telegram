@echo off
setlocal enabledelayedexpansion

echo ============================================
echo  Claude Code Telegram Bot - Build Script
echo ============================================
echo.

if not exist "pyproject.toml" (
    echo ERROR: pyproject.toml not found. Run from project root.
    pause
    exit /b 1
)

echo [1/5] Cleaning previous build...
if exist "build" rmdir /s /q "build"
if exist "dist" rmdir /s /q "dist"
if exist "claude-telegram-bot.spec" del /q "claude-telegram-bot.spec"
echo Done.
echo.

echo [2/5] Checking pyinstaller...
poetry run python -c "import PyInstaller" 2>nul
if errorlevel 1 (
    echo Installing pyinstaller...
    poetry add --dev "pyinstaller@^6.19.0" --python ">=3.11,<3.15"
) else (
    echo PyInstaller already installed.
)
echo.

echo [3/5] Building with PyInstaller...
poetry run pyinstaller --name claude-telegram-bot --add-data "src;src" src/main.py --onefile --clean
if errorlevel 1 (
    echo ERROR: Build failed!
    pause
    exit /b 1
)
echo Done.
echo.

echo [4/5] Verifying output...
if exist "dist\claude-telegram-bot.exe" (
    for %%A in ("dist\claude-telegram-bot.exe") do set SIZE=%%~zA
    echo SUCCESS: Binary created at dist\claude-telegram-bot.exe
    echo Size: !SIZE! bytes
) else (
    echo ERROR: Binary not found!
    pause
    exit /b 1
)
echo.

echo [5/5] Copying to D:\claude-code-telegram\...
if exist "D:\claude-code-telegram\" (
    copy /y "dist\claude-telegram-bot.exe" "D:\claude-code-telegram\telegram-bot.exe"
    echo Copy complete.
) else (
    echo D:\claude-code-telegram\ not found, skipping copy.
)
echo.

echo ============================================
echo  Build complete!
echo  Binary: D:\claude-code-telegram\telegram-bot.exe
echo ============================================
pause
