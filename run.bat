@echo off
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

echo [1/4] Checking Python...
python --version >nul 2>&1
if errorlevel 1 (
  echo [ERROR] Python is not installed or not in PATH.
  pause
  exit /b 1
)

echo [2/4] Configuring Git and updating to latest...
git config user.name >nul 2>&1
if errorlevel 1 git config --global user.name "aihiyo"
git config user.email >nul 2>&1
if errorlevel 1 git config --global user.email "gkwlgh0513@gmail.com"
git rebase --abort >nul 2>&1
git merge --abort >nul 2>&1
git fetch origin >nul 2>&1
if %errorlevel%==0 git reset --hard origin/main >nul 2>&1

echo [3/4] Installing requirements...
python -m pip install -q -r requirements.txt
if errorlevel 1 (
  echo [ERROR] pip install failed.
  pause
  exit /b 1
)

echo [4/4] Checking Chrome connection and Naver login...
python runner.py --check

rem Exit code 3 = a runner for this account is already running (duplicate start).

if %errorlevel%==3 (

  echo.

  echo [SKIP] Another runner is already running. Keep the existing runner window.

  echo This window will close in 5 seconds. Keep the existing runner window.

  timeout /t 5 /nobreak >nul

  exit /b 3

)


if errorlevel 1 (
  echo.
  echo Launching Chrome... Please log in to Naver in that window, then double-click run.bat again.
  call start_chrome.bat
  pause
  exit /b 1
)

:WATCH_LOOP
echo.
echo [READY] Watching for jobs... (Auto-updates when runner.py changes)
python runner.py --watch

rem Exit code 3 = a duplicate runner tried to start (single-instance lock).

if %errorlevel%==3 (

  echo.

  echo [SKIP] Another runner is already running. This window closes now.

  exit /b 3

)


if errorlevel 42 (
  echo.
  echo [UPDATE] runner.py updated, restarting automatically...
  goto WATCH_LOOP
)
pause
