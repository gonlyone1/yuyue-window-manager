param(
    [string]$InstallDir = "",
    [switch]$CheckOnly
)

$ErrorActionPreference = "Stop"
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$appExe = Join-Path $scriptDir "预约窗口管理助手.exe"
$appName = "预约窗口管理助手"

function Write-Step([string]$Text) {
    Write-Host ""
    Write-Host "============================================================" -ForegroundColor DarkGray
    Write-Host $Text -ForegroundColor Cyan
    Write-Host "============================================================" -ForegroundColor DarkGray
}

function Find-Edge {
    $candidates = @(
        (Join-Path ${env:ProgramFiles(x86)} "Microsoft\Edge\Application\msedge.exe"),
        (Join-Path $env:ProgramFiles "Microsoft\Edge\Application\msedge.exe"),
        (Join-Path $env:LOCALAPPDATA "Microsoft\Edge\Application\msedge.exe")
    )
    foreach ($p in $candidates) {
        if ($p -and (Test-Path $p)) { return $p }
    }
    try {
        $cmd = Get-Command msedge.exe -ErrorAction SilentlyContinue
        if ($cmd) { return $cmd.Source }
    } catch {}
    return $null
}

function Test-Admin {
    try {
        $id = [Security.Principal.WindowsIdentity]::GetCurrent()
        $p = New-Object Security.Principal.WindowsPrincipal($id)
        return $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    } catch { return $false }
}

$isAdmin = Test-Admin
if (-not $InstallDir) {
    # 默认不复制程序：直接使用当前便携文件夹，数据也在当前文件夹的 data 下。
    $InstallDir = $scriptDir
}

$os = [Environment]::OSVersion.Version
$is64 = [Environment]::Is64BitOperatingSystem
$edgePath = Find-Edge
$vcRuntime = Join-Path $env:WINDIR "System32\vcruntime140.dll"
$vcMsvcp = Join-Path $env:WINDIR "System32\msvcp140.dll"
$hasVc = (Test-Path $vcRuntime) -and (Test-Path $vcMsvcp)

Write-Host ""
Write-Host "  预约窗口管理助手 安装助手" -ForegroundColor Green
Write-Host "  环境检测 / 依赖安装 / 程序安装" -ForegroundColor DarkGray
Write-Host ""

if ($os.Major -lt 10) {
    Write-Host "  [错误] 需要 Windows 10 或 Windows 11。" -ForegroundColor Red
    if (-not $CheckOnly) { exit 1 }
    $osOk = $false
} else {
    $osOk = $true
}

if (-not $is64) {
    Write-Host "  [错误] 需要 64 位 Windows。" -ForegroundColor Red
    if (-not $CheckOnly) { exit 1 }
}

if (-not (Test-Path $appExe)) {
    Write-Host "  [错误] 找不到 预约窗口管理助手.exe。" -ForegroundColor Red
    Write-Host "  请先把整个便携包解压到同一个文件夹，再运行本安装助手。"
    if (-not $CheckOnly) { exit 1 }
}

Write-Step "1. 系统环境"
Write-Host "  Windows 版本 : $($os.Major).$($os.Minor).$($os.Build)"
Write-Host "  64 位系统    : $(if ($is64) { '是' } else { '否' })"
Write-Host "  当前权限     : $(if ($isAdmin) { '管理员' } else { '普通用户（安装 Edge 可能触发 UAC）' })"

Write-Step "2. Microsoft Edge"
if ($edgePath) {
    Write-Host "  [OK] Edge 已安装" -ForegroundColor Green
    Write-Host "  Edge 路径: $edgePath"
} else {
    Write-Host "  [缺少] 没有找到 Microsoft Edge。" -ForegroundColor Yellow
    if ($CheckOnly) {
        Write-Host "  安装时会尝试通过 winget 或官方安装包自动安装。"
    } else {
        $winget = Get-Command winget.exe -ErrorAction SilentlyContinue
        if ($winget) {
            Write-Host "  正在尝试用 winget 安装 Microsoft Edge..." -ForegroundColor Yellow
            try {
                & $winget.Source install --id Microsoft.Edge -e --silent --accept-package-agreements --accept-source-agreements
            } catch {
                Write-Host "  winget 安装失败: $($_.Exception.Message)" -ForegroundColor Red
            }
        } else {
            Write-Host "  本机没有 winget，尝试下载微软 Edge 官方企业安装包..." -ForegroundColor Yellow
            $msi = Join-Path $env:TEMP "MicrosoftEdgeEnterpriseX64.msi"
            try {
                Invoke-WebRequest -Uri "https://go.microsoft.com/fwlink/?linkid=2108834" -OutFile $msi -UseBasicParsing
                Write-Host "  安装包已下载，正在运行（可能弹出 UAC）..." -ForegroundColor Yellow
                Start-Process -FilePath "msiexec.exe" -ArgumentList "/i `"$msi`" /qn /norestart" -Verb RunAs -Wait
            } catch {
                Write-Host "  Edge 自动安装失败: $($_.Exception.Message)" -ForegroundColor Red
                Write-Host "  请手动安装 Edge: https://www.microsoft.com/edge/download"
            }
        }
        Start-Sleep -Seconds 3
        $edgePath = Find-Edge
        if ($edgePath) {
            Write-Host "  [OK] Edge 安装成功" -ForegroundColor Green
            Write-Host "  Edge 路径: $edgePath"
        } else {
            Write-Host "  [警告] Edge 仍未找到，预约功能无法使用。" -ForegroundColor Red
        }
    }
}

Write-Step "3. Visual C++ 运行库"
if ($hasVc) {
    Write-Host "  [OK] vcruntime140.dll / msvcp140.dll 存在" -ForegroundColor Green
} else {
    Write-Host "  [缺少] 系统缺少 VC++ 2015-2022 x64 运行库。" -ForegroundColor Yellow
    Write-Host "  程序包内已自带 VCRUNTIME，但 Edge 和系统组件可能需要完整运行库。"
    if ($CheckOnly) {
        Write-Host "  安装时会尝试通过 winget 或微软官方 vc_redist.x64.exe 安装。"
    } else {
        $winget = Get-Command winget.exe -ErrorAction SilentlyContinue
        if ($winget) {
            try {
                & $winget.Source install --id "Microsoft.VCRedist.2015+.x64" -e --silent --accept-package-agreements --accept-source-agreements
            } catch {
                Write-Host "  winget 安装失败: $($_.Exception.Message)" -ForegroundColor Red
            }
        }
        $checkAgain = (Test-Path $vcRuntime) -and (Test-Path $vcMsvcp)
        if (-not $checkAgain) {
            $vc = Join-Path $env:TEMP "vc_redist.x64.exe"
            try {
                Invoke-WebRequest -Uri "https://aka.ms/vs/17/release/vc_redist.x64.exe" -OutFile $vc -UseBasicParsing
                Write-Host "  正在安装 VC++ 运行库（可能弹出 UAC）..." -ForegroundColor Yellow
                Start-Process -FilePath $vc -ArgumentList "/install /quiet /norestart" -Verb RunAs -Wait
            } catch {
                Write-Host "  VC++ 自动安装失败: $($_.Exception.Message)" -ForegroundColor Red
            }
        }
        if ((Test-Path $vcRuntime) -and (Test-Path $vcMsvcp)) {
            Write-Host "  [OK] VC++ 运行库已安装" -ForegroundColor Green
        } else {
            Write-Host "  [警告] VC++ 仍不完整，程序可能仍可运行，但 Edge 可能异常。" -ForegroundColor Yellow
        }
    }
}

Write-Step "4. 预约窗口管理助手"
Write-Host "  程序目录: $InstallDir"
$oldInstall = Join-Path $env:LOCALAPPDATA "Programs\预约窗口管理助手"
if ((Test-Path $oldInstall) -and ($oldInstall -ne $InstallDir)) {
    Write-Host "  [提示] 检测到旧版安装目录：$oldInstall" -ForegroundColor Yellow
    Write-Host "         新版默认使用当前文件夹的便携版；旧目录的数据不共用。"
    Write-Host "         如果旧目录里有人员/设置，可先复制其 data 文件夹到当前目录。"
}
if ($CheckOnly) {
    Write-Host "  [检查模式] 不会复制文件，也不会安装程序。"
} else {
    New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
    $sourceFull = (Resolve-Path $scriptDir).Path
    $destFull = (Resolve-Path $InstallDir).Path
    if ($sourceFull -eq $destFull) {
        Write-Host "  已经在安装目录中，跳过复制。"
    } else {
        $running = Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -like "*预约窗口管理助手.exe" }
        if ($running) {
            Write-Host "  正在关闭已运行的预约窗口管理助手..." -ForegroundColor Yellow
            $running | Stop-Process -Force -ErrorAction SilentlyContinue
            Start-Sleep -Milliseconds 800
        }
        Copy-Item $appExe $InstallDir -Force
        foreach ($dir in @("_internal", "素材")) {
            $srcDir = Join-Path $scriptDir $dir
            $dstDir = Join-Path $InstallDir $dir
            if (Test-Path $srcDir) {
                if (Test-Path $dstDir) { Remove-Item $dstDir -Recurse -Force -ErrorAction SilentlyContinue }
                Copy-Item $srcDir $dstDir -Recurse -Force
            }
        }
        foreach ($f in @(
            "README.md", "README_便携版.txt", "CHANGELOG.md", "使用说明.txt",
            "启动预约助手.bat", "launcher.ps1", "创建桌面快捷方式.bat", "create_shortcut.vbs"
        )) {
            $srcFile = Join-Path $scriptDir $f
            if (Test-Path $srcFile) { Copy-Item $srcFile (Join-Path $InstallDir $f) -Force }
        }
        Write-Host "  程序文件已复制完成。"
    }

    # 下载来的 ZIP 会带 Zone.Identifier，Windows 每次启动都可能弹“安全警告”。
    try {
        Get-ChildItem -LiteralPath $InstallDir -Recurse -File -ErrorAction SilentlyContinue |
            Unblock-File -ErrorAction SilentlyContinue
        Write-Host "  已解除下载锁定（避免每次启动都弹安全警告）。"
    } catch {
        Write-Host "  解除下载锁定失败，首次启动时请点“运行”。" -ForegroundColor Yellow
    }

    $desktop = [Environment]::GetFolderPath("Desktop")
    if ($desktop -and (Test-Path (Join-Path $InstallDir "预约窗口管理助手.exe"))) {
        try {
            $ws = New-Object -ComObject WScript.Shell
            $shortcut = $ws.CreateShortcut((Join-Path $desktop "预约窗口管理助手.lnk"))
            $shortcut.TargetPath = Join-Path $InstallDir "预约窗口管理助手.exe"
            $shortcut.WorkingDirectory = $InstallDir
            $shortcut.IconLocation = (Join-Path $InstallDir "预约窗口管理助手.exe") + ",0"
            $shortcut.Description = "预约窗口管理助手"
            $shortcut.Save()
            Write-Host "  桌面快捷方式已创建。"
        } catch {
            Write-Host "  桌面快捷方式创建失败: $($_.Exception.Message)" -ForegroundColor Yellow
        }
    }
}

Write-Step "5. 检查结果"
Write-Host "  程序目录 : $InstallDir"
Write-Host "  程序位置 : $(Join-Path $InstallDir '预约窗口管理助手.exe')"
Write-Host "  数据目录 : $(Join-Path $InstallDir 'data')"
Write-Host "  Edge 路径: $(if ($edgePath) { $edgePath } else { '未找到' })"
Write-Host "  VC++ 状态: $(if ((Test-Path $vcRuntime) -and (Test-Path $vcMsvcp)) { '完整' } else { '不完整' })"
Write-Host ""
Write-Host "  注意事项：" -ForegroundColor DarkGray
Write-Host "  - 本程序自带 Python/Tk 运行环境，不需要额外安装 Python；"
Write-Host "  - 第一次运行共享模式时，程序会复制本机 Edge 登录状态；"
Write-Host "  - 9 个独立配置建议 16GB 内存；"
Write-Host "  - 火绒/360 若拦截调试端口，需卸载/放行，或改用普通窗口模式。"

if (-not $CheckOnly) {
    $destExe = Join-Path $InstallDir "预约窗口管理助手.exe"
    if (Test-Path $destExe) {
        Write-Host ""
        Write-Host "  环境检查完成，正在启动程序..." -ForegroundColor Green
        Start-Process -FilePath $destExe -WorkingDirectory $InstallDir
    }
}
