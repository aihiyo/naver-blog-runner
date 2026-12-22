@echo off

title NaverBlogRunner - moonikotin

cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

set "ACCOUNT=moonikotin"

set "CHROME_BAT=start_chrome_moonikotin.bat"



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



rem Wait for the other runner's git lock (.runner_git.lock) so pull/commit never overlap.

rem Gives up after about a minute and continues anyway.

set "LOCK_WAIT=0"

set "LOCK_HELD="



:WAIT_LOCK

if not exist ".runner_git.lock" goto GOT_LOCK

set /a LOCK_WAIT+=1

if %LOCK_WAIT% GEQ 60 goto RUN_GIT

ping -n 2 127.0.0.1 >nul

goto WAIT_LOCK



:GOT_LOCK

echo %RANDOM%%RANDOM%> ".runner_git.lock"

set "LOCK_HELD=1"



:RUN_GIT

git rebase --abort >nul 2>&1

git merge --abort >nul 2>&1

git fetch origin >nul 2>&1

if %errorlevel%==0 git reset --hard origin/main >nul 2>&1

if defined LOCK_HELD del /q ".runner_git.lock" >nul 2>&1

set "LOCK_HELD="



echo [3/4] Installing requirements...

python -m pip install -q -r requirements.txt

if errorlevel 1 (

  echo [ERROR] pip install failed.

  pause

  exit /b 1

)



echo [4/4] Checking Chrome connection and Naver login for %ACCOUNT%...

python runner.py --check --account %ACCOUNT%

rem Exit code 3 = a runner for this account is already running (duplicate start).

if %errorlevel%==3 (

  echo.

  echo [SKIP] Another runner is already running for this account.

  echo This window will close in 5 seconds. Keep the existing runner window.

  timeout /t 5 /nobreak >nul

  exit /b 3

)



if errorlevel 1 (

  echo.

  echo Chrome for %ACCOUNT% is not connected, or Naver is not logged in.

  echo Launching %ACCOUNT% Chrome... Log in to Naver with %ACCOUNT% in that window,

  echo then run this file again.

  call %CHROME_BAT%

  pause

  exit /b 1

)



:WATCH_LOOP

echo.

echo [READY] Watching %ACCOUNT% jobs only... (Auto-updates when runner.py changes)

python runner.py --watch --account %ACCOUNT%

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

