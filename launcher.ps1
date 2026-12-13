$ErrorActionPreference = 'Stop'
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$log = Join-Path $dir '启动失败.log'
try {
    Set-Location -LiteralPath $dir

    function Start-NoShell([string]$file, [string[]]$arguments = @()) {
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = $file
        $psi.WorkingDirectory = $dir
        $psi.UseShellExecute = $false
        if ($arguments.Count -gt 0) {
            $psi.Arguments = ($arguments | ForEach-Object { '"' + $_ + '"' }) -join ' '
        }
        [System.Diagnostics.Process]::Start($psi) | Out-Null
    }

    $exe = Join-Path $dir '预约窗口管理助手.exe'
    if (Test-Path -LiteralPath $exe) {
        Start-NoShell $exe
        exit 0
    }

    $pyw = Get-Command 'pyw.exe' -ErrorAction SilentlyContinue
    $script = Join-Path $dir '预约窗口管理助手.py'
    if ($pyw -and (Test-Path -LiteralPath $script)) {
        Start-NoShell $pyw.Source @('-3', $script)
        exit 0
    }

    $pythonw = Get-Command 'pythonw.exe' -ErrorAction SilentlyContinue
    if ($pythonw -and (Test-Path -LiteralPath $script)) {
        Start-NoShell $pythonw.Source @($script)
        exit 0
    }

    throw '没有找到 预约窗口管理助手.exe，也没有找到可用的 Python。'
}
catch {
    $msg = "启动失败：$($_.Exception.Message)`r`n`r`n请确认 预约窗口管理助手.exe 和 _internal 文件夹在同一个目录。`r`n详细信息已写入：$log"
    try { Add-Content -LiteralPath $log -Value ("[" + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + "] " + $_.Exception.ToString()) -Encoding UTF8 } catch {}
    try {
        Add-Type -AssemblyName System.Windows.Forms
        [System.Windows.Forms.MessageBox]::Show($msg, '预约窗口管理助手', 'OK', 'Error') | Out-Null
    } catch {}
    exit 1
}
