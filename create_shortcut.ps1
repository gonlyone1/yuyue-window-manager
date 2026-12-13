$ErrorActionPreference = 'Stop'
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$exe = Join-Path $dir '预约窗口管理助手.exe'
$bat = Join-Path $dir '启动预约助手.bat'
if (Test-Path $bat) {
    $target = $bat
} elseif (Test-Path $exe) {
    $target = $exe
} else {
    $target = $bat
}
$ico = Join-Path $dir '素材\图标.ico'
if (Test-Path $ico) {
    $icon = "$ico,0"
} elseif (Test-Path $exe) {
    $icon = "$exe,0"
} else {
    $icon = "$env:SystemRoot\System32\shell32.dll,21"
}
$desktop = [Environment]::GetFolderPath('Desktop')
$lnkPath = Join-Path $desktop '预约窗口管理助手.lnk'
$ws = New-Object -ComObject WScript.Shell
$shortcut = $ws.CreateShortcut($lnkPath)
$shortcut.TargetPath = $target
$shortcut.WorkingDirectory = $dir
$shortcut.IconLocation = $icon
$shortcut.Description = '预约窗口管理助手'
if ($target -eq $bat) {
    $shortcut.WindowStyle = 7
}
$shortcut.Save()
try { ie4uinit.exe -show | Out-Null } catch {}
Write-Host ""
Write-Host "已创建桌面快捷方式：$lnkPath" -ForegroundColor Green
Write-Host "目标：$target"
Write-Host ""
