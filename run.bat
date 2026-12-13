@echo off
cd /d "%~dp0"

echo [1/3] Checking Python...
python --version >nul 2>&1
if errorlevel 1 (
  echo [ERROR] Python is not installed or not in PATH.
  echo Please install Python 3.10+ from https://www.python.org/downloads/ and check "Add python.exe to PATH".
  pause
  exit /b 1
)

echo [2/3] Installing requirements...
python -m pip install -q -r requirements.txt
if errorlevel 1 (
  echo [ERROR] pip install failed.
  pause
  exit /b 1
)

echo [3/3] Checking Chrome connection and Naver login...
python runner.py --check
if errorlevel 1 (
  echo.
  echo Launching Chrome... Please log in to Naver in that window, then run run.bat again.
  call start_chrome.bat
  pause
  exit /b 1
)

echo.
echo [READY] Watching for jobs... (Press Ctrl+C to stop)
python runner.py --watch
pause
