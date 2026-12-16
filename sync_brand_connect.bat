@echo off
setlocal
cd /d "%~dp0"

echo ==========================================================
echo   Naver BRAND CONNECT lookup (sales + IT deals)
echo ==========================================================
echo.
echo   Needs the two Chrome windows from start_all.bat to be open
echo   (moonikotin : port 9222, gkwlgh20 : port 9224) and logged in.
echo   Reads: sales dashboard, product finder, issued links.
echo   Saves: reports\brand_connect.json (git push attempted).
echo   Phone: Pickle app - Pickle Control Board - Brand Connect tab.
echo.

python --version >nul 2>&1
if errorlevel 1 (
  echo [ERROR] Python is not installed or not in PATH.
  pause
  exit /b 1
)

python -m pip install -q -r requirements.txt

python brand_connect.py %*
set RC=%ERRORLEVEL%
echo.
if "%RC%"=="0" goto OK
echo [WARN] Some accounts could not be read. See the messages above.
:OK
echo Results: reports\brand_connect.json
echo.
pause
endlocal
exit /b %RC%
