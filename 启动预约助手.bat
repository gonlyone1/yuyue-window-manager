@echo off
setlocal
pushd "%~dp0"
if not exist "%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" goto nops
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "launcher.ps1"
popd
exit /b 0

:nops
echo PowerShell not found. Please run the application exe directly.
pause
