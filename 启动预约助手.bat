@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='SilentlyContinue'; Get-ChildItem -LiteralPath '%~dp0' -Recurse -File | Unblock-File; $exe=Get-ChildItem -LiteralPath '%~dp0' -Filter '*.exe' | Select-Object -First 1; if($exe){Start-Process -FilePath $exe.FullName}"
