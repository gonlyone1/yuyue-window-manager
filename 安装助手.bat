@echo off
cd /d "%~dp0"
echo Checking environment and installing missing dependencies...
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "install_helper.ps1"
if errorlevel 1 (
    echo.
    echo INSTALL FAILED
) else (
    echo.
    echo CHECK DONE
)
pause
