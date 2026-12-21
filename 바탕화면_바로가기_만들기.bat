@echo off
setlocal
cd /d "%~dp0"

rem ==========================================================
rem   Create a Desktop shortcut: Naver Blog Runner (GUI)
rem   - Shortcut target: pythonw.exe "naver_blog_gui.pyw"
rem   - Uses PowerShell WScript.Shell (no extra packages)
rem ==========================================================

where python >nul 2>&1
if errorlevel 1 (
  echo [ERROR] Python is not installed or not in PATH.
  pause
  exit /b 1
)

python "%~dp0make_desktop_shortcut.py"
if errorlevel 1 (
  echo.
  echo [WARN] Could not create the desktop shortcut. See the message above.
  pause
  exit /b 1
)

echo.
echo Done. Double-click the shortcut on your Desktop to open Naver Blog Runner.
pause
endlocal
exit /b 0
