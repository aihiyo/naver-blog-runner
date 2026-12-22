@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

echo ==========================================================
echo   Naver Blog Runner - start all (one click)
echo ==========================================================
echo.
echo   1) Chrome for moonikotin  (debug port 9222)
echo   2) Chrome for gkwlgh20    (debug port 9224)
echo   3) Brand Connect sync     (one time, minimized)
echo   4) Runner moonikotin      (minimized, taskbar)
echo   5) Runner gkwlgh20        (minimized, taskbar)
echo.
echo   Keep the two minimized runner windows and both Chrome
echo   windows open. Close them only when you want to stop.
echo   Queue status: Pickle app - Pickle Control Board - Blog tab.
echo   Brand Connect results: Pickle Control Board - Brand Connect tab.
echo.
echo   Brand Connect sync also runs automatically once when you start
echo   (it waits up to 60s for Chrome CDP and for any runner that is drafting, then updates
echo   reports\brand_connect.json and pushes). To run it again, double-click
echo   sync_brand_connect.bat (uses the same Chromes, 9222 / 9224).
echo.

echo [1/5] Starting Chrome for moonikotin...
call "%~dp0start_chrome_moonikotin.bat"

echo [2/5] Starting Chrome for gkwlgh20...
call "%~dp0start_chrome_gkwlgh20.bat"

echo [wait] Giving Chrome 6 seconds to open its debug ports...
timeout /t 6 /nobreak >nul

echo [3/5] Starting Brand Connect auto sync (minimized, one time)...
start /min "NaverBlogRunner - BrandConnect" cmd /c call "%~dp0sync_brand_connect.bat" --auto

echo [4/5] Starting runner for moonikotin (minimized)...
start /min "NaverBlogRunner - moonikotin" cmd /c "%~dp0run_moonikotin.bat"

echo [5/5] Starting runner for gkwlgh20 (minimized)...
start /min "NaverBlogRunner - gkwlgh20" cmd /c "%~dp0run_gkwlgh20.bat"

echo.
echo Done. Two minimized runner windows and one Brand Connect sync window
echo are now on the taskbar. The sync window closes by itself when done.
echo If a Chrome window asks for a Naver login, log in once with that account
echo and the runner will continue by itself.
echo This window closes itself in 15 seconds.
timeout /t 15 /nobreak >nul
endlocal
exit /b 0
