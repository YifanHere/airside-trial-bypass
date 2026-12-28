#requires -Version 7.0
<#
.SYNOPSIS
    还原 Airside 试用期绕过所做的本机修改。

.DESCRIPTION
    停止 Airside、启动器和本地伪服务器；移除 hosts 映射和本项目的本地 CA；
    从 local\backup 恢复原始 Airside.exe、AirsideLauncher.exe 和 licence.json。
    需要管理员权限，未提权时脚本会自动请求提权。
#>

$ErrorActionPreference = 'Continue'
$root = $PSScriptRoot
$localDir = Join-Path $root 'local'
$backupDir = Join-Path $localDir 'backup'
$hostsPath = Join-Path $env:WINDIR 'System32\drivers\etc\hosts'
$installDir = Join-Path $env:LOCALAPPDATA 'Airside'
$dataDir = Join-Path $env:APPDATA 'Airside'
$licencePath = Join-Path $dataDir 'licence.json'

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator
)
if (-not $isAdmin) {
    $process = Start-Process -FilePath (Get-Process -Id $PID).Path `
        -Verb RunAs `
        -ArgumentList @(
            '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSCommandPath`""
        ) `
        -PassThru -Wait
    exit $process.ExitCode
}

Write-Host '正在停止 Airside、启动器和本地伪服务器...'
Get-Process -Name Airside, AirsideLauncher -ErrorAction SilentlyContinue |
    Stop-Process -Force -ErrorAction SilentlyContinue

$pidFile = Join-Path $localDir 'fake_airside_server.pid'
if (Test-Path -LiteralPath $pidFile) {
    $rawPid = Get-Content -LiteralPath $pidFile -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($rawPid -match '^\d+$') {
        $serverProcess = Get-CimInstance Win32_Process -Filter "ProcessId=$rawPid" -ErrorAction SilentlyContinue
        if ($serverProcess -and $serverProcess.CommandLine -like '*fake_airside_server.py*') {
            Stop-Process -Id ([int]$rawPid) -Force -ErrorAction SilentlyContinue
        }
    }
    Remove-Item -LiteralPath $pidFile -Force -ErrorAction SilentlyContinue
}
Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
    Where-Object {
        $_.Name -match '^pythonw?\.exe$' -and
        $_.CommandLine -like '*fake_airside_server.py*'
    } |
    ForEach-Object {
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }
Start-Sleep -Milliseconds 700

Write-Host '正在移除 hosts 中的 Airside 映射...'
$mappingPattern = '^\s*127\.0\.0\.1\s+account\.airsideatc\.com(\s|$)'
$markerPattern = '^# Airside trial bypass\s*$'
$hostsLines = @(Get-Content -LiteralPath $hostsPath -ErrorAction SilentlyContinue |
    Where-Object { $_ -notmatch $mappingPattern -and $_ -notmatch $markerPattern })
Set-Content -LiteralPath $hostsPath -Value $hostsLines -Encoding ASCII
ipconfig /flushdns | Out-Null
Write-Host '已移除 Airside 的 hosts 映射（其它 hosts 记录保持不变）。'

Write-Host '正在移除 Airside Local CA...'
$caThumbprint = $null
$caCrt = Join-Path $localDir 'certs\ca.crt'
if (Test-Path -LiteralPath $caCrt) {
    try {
        $caThumbprint = ([System.Security.Cryptography.X509Certificates.X509Certificate2]::new($caCrt)).Thumbprint
    } catch { }
}
foreach ($store in @('LocalMachine', 'CurrentUser')) {
    Get-ChildItem "Cert:\$store\Root" -ErrorAction SilentlyContinue |
        Where-Object {
            $_.Subject -like '*CN=Airside Local CA*' -or
            ($caThumbprint -and $_.Thumbprint -eq $caThumbprint)
        } |
        ForEach-Object {
            Remove-Item -LiteralPath ("Cert:\$store\Root\" + $_.Thumbprint) -Force -ErrorAction SilentlyContinue
            Write-Host "已移除 CA：$($_.Thumbprint)"
        }
}

Write-Host '正在恢复原始可执行文件...'
$restorePairs = @(
    @{ Target = (Join-Path $installDir 'Airside.exe'); Backup = (Join-Path $backupDir 'Airside.exe.orig') },
    @{ Target = (Join-Path $installDir 'AirsideLauncher.exe'); Backup = (Join-Path $backupDir 'AirsideLauncher.exe.orig') }
)
foreach ($pair in $restorePairs) {
    if (Test-Path -LiteralPath $pair.Backup) {
        if (Test-Path -LiteralPath $pair.Target) {
            try { (Get-Item -LiteralPath $pair.Target).IsReadOnly = $false } catch { }
        }
        Copy-Item -LiteralPath $pair.Backup -Destination $pair.Target -Force
        Write-Host "已恢复 $($pair.Target)"
    } else {
        Write-Warning "找不到备份 $($pair.Backup)，未恢复 $($pair.Target)"
    }
}

Write-Host '正在恢复许可证...'
$licenceBackup = Join-Path $backupDir 'licence.json.orig'
if (Test-Path -LiteralPath $licenceBackup) {
    if (Test-Path -LiteralPath $licencePath) {
        try { (Get-Item -LiteralPath $licencePath).IsReadOnly = $false } catch { }
    }
    Copy-Item -LiteralPath $licenceBackup -Destination $licencePath -Force
    Write-Host "已恢复 $licencePath"
} else {
    Write-Warning "找不到许可证备份 $licenceBackup，未恢复许可证。"
}

Write-Host ''
Write-Host '卸载/还原完成。'
Write-Host 'local\ 目录中的备份、日志和证书文件仍然保留；如需彻底清理可手动删除整个 local\ 目录。'
