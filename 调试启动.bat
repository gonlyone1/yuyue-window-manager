@echo off
setlocal
cd /d "%~dp0"
echo 正在以调试模式启动，关闭程序前请保留此黑窗口，以便查看错误信息。
echo.
where py.exe >nul 2>nul
if not errorlevel 1 (
    py -3 "预约窗口管理助手.py"
) else (
    python "预约窗口管理助手.py"
)
echo.
echo 程序已退出。如果上方有错误信息，请截图或复制给开发者。
pause
