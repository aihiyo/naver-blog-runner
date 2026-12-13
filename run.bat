@echo off
chcp 65001 >nul
cd /d "%~dp0"

rem 새 작업이 올라올 때까지 계속 대기하며 처리합니다.
rem 한 번만 돌리려면 아래 줄의 --watch 를 지우세요.

python -m pip install -q -r requirements.txt
python runner.py --check
if errorlevel 2 (
  echo.
  echo 열린 크롬 창에서 네이버 로그인을 먼저 해주세요.
  pause
  exit /b 1
)

python runner.py --watch
pause
