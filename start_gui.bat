@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

rem ==========================================================
rem   Naver Blog Runner - GUI launcher (no console window)
rem   - Runs naver_blog_gui.pyw with pythonw (no black window)
rem   - If pythonw is missing, falls back to python
rem ==========================================================

where pythonw >nul 2>&1
if not errorlevel 1 (
  start "" pythonw "%~dp0naver_blog_gui.pyw"
  exit /b 0
)

where python >nul 2>&1
if errorlevel 1 (
  echo [ERROR] Python is not installed or not in PATH.
  echo Install Python 3.10+ from python.org ^(tick "Add python.exe to PATH"^).
  pause
  exit /b 1
)

echo [INFO] pythonw was not found. Starting with python...
start "" python "%~dp0naver_blog_gui.py"
exit /b 0
