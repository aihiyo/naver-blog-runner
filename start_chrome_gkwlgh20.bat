@echo off
setlocal
set "PORT=9224"
set "PROFILE=%LOCALAPPDATA%\NaverBlogRunner\chrome-profile-gkwlgh20"

set "CHROME="
if exist "%ProgramFiles%\Google\Chrome\Application\chrome.exe" set "CHROME=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
if not defined CHROME if exist "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe" set "CHROME=%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
if not defined CHROME if exist "%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe" set "CHROME=%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"
if not defined CHROME for /f "delims=" %%i in ('where chrome.exe 2^>nul') do set "CHROME=%%i"

if not defined CHROME (
  echo.
  echo [ERROR] Chrome not found. Please install Google Chrome first.
  echo.
  pause
  exit /b 1
)

powershell -NoProfile -Command "try { (Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:%PORT%/json/version' -TimeoutSec 2) | Out-Null; exit 0 } catch { exit 1 }" >nul 2>&1
if %errorlevel%==0 (
  echo [OK] Runner Chrome for gkwlgh20 is already running on port %PORT%.
  exit /b 0
)

if not exist "%PROFILE%" mkdir "%PROFILE%"

echo Starting Runner Chrome for gkwlgh20 on port %PORT%...
echo Please log in to Naver with the gkwlgh20 account in the opened Chrome window.
start "" "%CHROME%" --remote-debugging-port=%PORT% --user-data-dir="%PROFILE%" --no-first-run --no-default-browser-check https://blog.naver.com

endlocal
