@echo off
cd /d "%~dp0"
echo Installing dependencies and app...
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "install_helper.ps1"
if errorlevel 1 (
    echo.
    echo INSTALL FAILED
) else (
    echo.
    echo INSTALL DONE
)
pause
