$ErrorActionPreference = 'Stop'
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $dir

$app = Join-Path $dir '预约窗口管理助手.py'
$exe = Join-Path $dir '预约窗口管理助手.exe'
$internal = Join-Path $dir '_internal'
$asset = Join-Path $dir '素材'
$readme = Join-Path $dir 'README_便携版.txt'
$launcher = Join-Path $dir '启动预约助手.bat'
$shortcutBat = Join-Path $dir '创建桌面快捷方式.bat'
$shortcutPs1 = Join-Path $dir 'create_shortcut.ps1'
$shortcutVbs = Join-Path $dir 'create_shortcut.vbs'

foreach ($p in @($app, $exe, $internal, $asset, $readme)) {
    if (-not (Test-Path $p)) { throw "缺少文件/目录：$p" }
}

$text = Get-Content $app -Encoding UTF8 -Raw
$m = [regex]::Match($text, 'APP_VERSION\s*=\s*"([^"]+)"')
if (-not $m.Success) { throw '无法读取 APP_VERSION' }
$version = $m.Groups[1].Value

$releaseDir = Join-Path $dir '发布'
New-Item -ItemType Directory -Force -Path $releaseDir | Out-Null
$stage = Join-Path $env:TEMP ("YuyuePortable_" + $version + "_" + [Guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory -Force -Path $stage | Out-Null

try {
    Copy-Item $exe $stage
    Copy-Item $internal $stage -Recurse
    Copy-Item $asset $stage -Recurse
    Copy-Item $readme $stage
    foreach ($doc in @('使用说明.txt', 'README.md', 'CHANGELOG.md')) {
        $docPath = Join-Path $dir $doc
        if (Test-Path $docPath) { Copy-Item $docPath $stage }
    }
    if (Test-Path $launcher) { Copy-Item $launcher $stage }
    $launcherPs1 = Join-Path $dir 'launcher.ps1'
    if (Test-Path $launcherPs1) { Copy-Item $launcherPs1 $stage }
    if (Test-Path $shortcutBat) { Copy-Item $shortcutBat $stage }
    if (Test-Path $shortcutPs1) { Copy-Item $shortcutPs1 $stage }
    if (Test-Path $shortcutVbs) { Copy-Item $shortcutVbs $stage }
    foreach ($extra in @('安装助手.bat', 'install_helper.ps1')) {
        $extraPath = Join-Path $dir $extra
        if (Test-Path $extraPath) { Copy-Item $extraPath $stage }
    }

    # 绝不打进发布包的内容：data（人员/身份证/登录 Cookie）、日志、旧快捷方式、测试图
    Get-ChildItem $stage -Recurse -Force -Include '*.log','*.lnk','_*.png' -ErrorAction SilentlyContinue |
        Remove-Item -Force -ErrorAction SilentlyContinue

    $zip = Join-Path $releaseDir ("预约窗口管理助手_v{0}_便携版.zip" -f $version)
    if (Test-Path $zip) { Remove-Item $zip -Force }
    Compress-Archive -Path (Join-Path $stage '*') -DestinationPath $zip -CompressionLevel Optimal
    $sizeMb = [math]::Round((Get-Item $zip).Length / 1MB, 1)
    Write-Host ""
    Write-Host ("已生成：{0}（{1} MB）" -f $zip, $sizeMb) -ForegroundColor Green
    Write-Host "包内不含 data、Edge登录配置、预约人员信息。" -ForegroundColor Yellow
    Write-Host ""
}
finally {
    Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue
}
