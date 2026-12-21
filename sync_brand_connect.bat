@echo off
setlocal
cd /d "%~dp0"

rem --auto : run by start_all.bat once at startup (no pause; waits for CDP and locks)
set "AUTO="
set "PYARGS=%*"
if /i "%~1"=="--auto" (
  set "AUTO=1"
  set "PYARGS=--wait-cdp 20 --lock-wait 300"
)

echo ==========================================================
echo   Naver BRAND CONNECT lookup (sales + IT deals)
echo ==========================================================
echo.
echo   Needs the Chrome window from start_all.bat to be open
echo   (moonikotin : port 9222, gkwlgh20 : port 9224) and logged in.
echo   Reads: sales dashboard, product finder, issued links.
echo   Saves: reports\brand_connect.json (git push attempted).
echo   Waits while a runner is drafting (shared write lock).
echo   Phone: Pickle app - Pickle Control Board - Brand Connect tab.
echo.

python --version >nul 2>&1
if errorlevel 1 (
  echo [ERROR] Python is not installed or not in PATH.
  if not defined AUTO pause
  exit /b 1
)

python -m pip install -q -r requirements.txt

python brand_connect.py %PYARGS%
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
