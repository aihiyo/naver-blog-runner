@echo off
setlocal
cd /d "%~dp0"

rem Python I/O in UTF-8: git output (Korean) must not fail with cp949 UnicodeDecodeError on Windows.
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

rem --auto : run by start_all.bat once at startup (no pause; waits for CDP and locks)
set "AUTO="
set "WAIT_CDP=60"
set "LOCK_WAIT=300"
set "PYARGS="
if /i "%~1"=="--auto" (
  set "AUTO=1"
) else (
  if not "%~1"=="" set "PYARGS=%*"
)

echo ==========================================================
echo   Naver BRAND CONNECT lookup (sales + IT deals)
echo ==========================================================
echo.
echo   Needs the Chrome window for moonikotin (debug port 9222) open
echo   and logged in. If it is not running, this starts it for you.
echo   Reads: sales dashboard, product finder, issued links.
echo   Saves: reports\brand_connect.json (git push attempted).
echo   Waits up to %WAIT_CDP%s for Chrome CDP and while a runner is drafting.
echo   Phone: Pickle app - Pickle Control Board - Brand Connect tab.
echo.

python --version >nul 2>&1
if errorlevel 1 (
  echo [ERROR] Python is not installed or not in PATH.
  if not defined AUTO pause
  exit /b 1
)

python -m pip install -q -r requirements.txt

rem Manual run only: make sure the moonikotin Chrome (port 9222) is open first.
rem (--auto is called by start_all.bat, which already launched the Chrome windows.)
if defined AUTO goto SKIP_CHROME_CHECK
powershell -NoProfile -Command "try { (Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:9222/json/version' -TimeoutSec 2) | Out-Null; exit 0 } catch { exit 1 }" >nul 2>&1
if not errorlevel 1 goto SKIP_CHROME_CHECK
echo [INFO] Chrome for moonikotin port 9222 is not running. Starting it now...
call "%~dp0start_chrome_moonikotin.bat"
:SKIP_CHROME_CHECK

python brand_connect.py --wait-cdp %WAIT_CDP% --lock-wait %LOCK_WAIT% %PYARGS%
set RC=%ERRORLEVEL%
echo.
if "%RC%"=="0" goto OK
if "%RC%"=="3" (
  echo [INFO] Skipped: a blog runner is writing a post right now. Try again later.
) else (
  echo [WARN] Some accounts could not be read. See the messages above.
)
:OK
echo Results: reports\brand_connect.json
echo.
if defined AUTO exit /b %RC%
pause
endlocal
exit /b %RC%
