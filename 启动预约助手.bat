@echo off
setlocal
cd /d "%~dp0"
for %%F in ("*.exe") do (
    start "" "%%~fF"
    exit /b 0
)
echo App exe not found.
pause
