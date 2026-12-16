@echo off
setlocal
cd /d "%~dp0"

echo ==========================================================
echo   Naver Blog Runner - start all (one click)
echo ==========================================================
echo.
echo   1) Chrome for moonikotin  (debug port 9222)
echo   2) Chrome for gkwlgh20    (debug port 9224)
echo   3) Runner moonikotin      (minimized, taskbar)
echo   4) Runner gkwlgh20        (minimized, taskbar)
echo.
echo   Keep the two minimized runner windows and both Chrome
echo   windows open. Close them only when you want to stop.
echo   Queue status: Pickle app - Pickle Control Board - Blog tab.
echo.
echo   Brand Connect sales + IT deals : double-click sync_brand_connect.bat
echo   (uses the same two Chromes, 9222 / 9224; results in the Brand Connect tab)
echo.

echo [1/4] Starting Chrome for moonikotin...
call "%~dp0start_chrome_moonikotin.bat"

echo [2/4] Starting Chrome for gkwlgh20...
call "%~dp0start_chrome_gkwlgh20.bat"

echo [wait] Giving Chrome 6 seconds to open its debug ports...
timeout /t 6 /nobreak >nul

echo [3/4] Starting runner for moonikotin (minimized)...
start /min "NaverBlogRunner - moonikotin" cmd /c "%~dp0run_moonikotin.bat"

echo [4/4] Starting runner for gkwlgh20 (minimized)...
start /min "NaverBlogRunner - gkwlgh20" cmd /c "%~dp0run_gkwlgh20.bat"

echo.
echo Done. Two minimized runner windows are now on the taskbar.
echo If a Chrome window asks for a Naver login, log in once with that account
echo and the runner will continue by itself.
echo This window closes itself in 15 seconds.
timeout /t 15 /nobreak >nul
endlocal
exit /b 0
