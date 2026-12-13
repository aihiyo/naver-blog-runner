@echo off
chcp 65001 >nul
setlocal

rem ---------------------------------------------------------------
rem 네이버 블로그 러너용 크롬 실행 (원격 디버깅 포트 9222)
rem 이 창에서 blog.naver.com 에 한 번만 로그인해 두면 세션이 유지됩니다.
rem ---------------------------------------------------------------

set "PORT=9222"
set "PROFILE=%LOCALAPPDATA%\NaverBlogRunner\chrome-profile"

set "CHROME="
if exist "%ProgramFiles%\Google\Chrome\Application\chrome.exe" set "CHROME=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
if not defined CHROME if exist "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe" set "CHROME=%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
if not defined CHROME if exist "%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe" set "CHROME=%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"
if not defined CHROME for /f "delims=" %%i in ('where chrome.exe 2^>nul') do set "CHROME=%%i"

if not defined CHROME (
  echo.
  echo [오류] 크롬을 찾지 못했습니다.
  echo 크롬을 설치한 뒤 다시 실행하거나, 아래 명령에서 경로만 바꿔 직접 실행하세요.
  echo   chrome.exe --remote-debugging-port=%PORT% --user-data-dir="%PROFILE%" https://blog.naver.com
  echo.
  pause
  exit /b 1
)

rem 이미 디버깅 모드로 떠 있으면 중복 실행하지 않습니다.
powershell -NoProfile -Command "try { (Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:%PORT%/json/version' -TimeoutSec 2) | Out-Null; exit 0 } catch { exit 1 }" >nul 2>&1
if %errorlevel%==0 (
  echo 이미 디버깅 모드 크롬이 실행 중입니다. 그 창에서 blog.naver.com 에 로그인되어 있는지 확인하세요.
  exit /b 0
)

if not exist "%PROFILE%" mkdir "%PROFILE%"

echo 크롬을 디버깅 모드로 실행합니다. ^(포트 %PORT%^)
echo 처음 한 번은 이 창에서 네이버에 로그인해 주세요.
start "" "%CHROME%" --remote-debugging-port=%PORT% --user-data-dir="%PROFILE%" --no-first-run --no-default-browser-check https://blog.naver.com

endlocal
