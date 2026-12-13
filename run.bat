@echo off
cd /d "%~dp0"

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
if errorlevel 42 (
  echo.
  echo [UPDATE] runner.py updated, restarting automatically...
  goto WATCH_LOOP
)
pause
