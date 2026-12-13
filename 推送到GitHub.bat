@echo off
cd /d "%~dp0"
git push -u origin main --tags
if errorlevel 1 (
  echo.
  echo PUSH FAILED
  echo Please copy the error above and send it back.
) else (
  echo.
  echo PUSH OK
)
pause
