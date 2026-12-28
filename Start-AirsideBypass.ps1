#requires -Version 7.0
<#
.SYNOPSIS
    启动 Airside 本地伪服务器，并按需打开 Airside 启动器。

.DESCRIPTION
    正常使用前请先以管理员身份运行 Setup-AirsideBypass.ps1。本脚本会检查
    本地证书、受信任根和 hosts 映射，然后启动 server/fake_airside_server.py。
    它不会修改系统证书或 hosts。

.PARAMETER ServerOnly
    只启动本地伪服务器，不打开 AirsideLauncher。

.PARAMETER InstallDir
    Airside 安装目录，默认 %LOCALAPPDATA%\Airside。
#>
param(
    [switch]$ServerOnly,
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'Airside')
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$localDir = Join-Path $root 'local'
$logDir = Join-Path $localDir 'logs'
$certDir = Join-Path $localDir 'certs'
$caCrt = Join-Path $certDir 'ca.crt'
$serverCrt = Join-Path $certDir 'server.crt'
$serverKey = Join-Path $certDir 'server.key'
$serverScript = Join-Path $root 'server\fake_airside_server.py'
$baseLicence = Join-Path $localDir 'decrypted\licence.json.dec'
$pidFile = Join-Path $localDir 'fake_airside_server.pid'

function Get-RepoPython {
    $venvPython = Join-Path $root '.venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $venvPython) {
        return $venvPython
    }
    $pythonCommand = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($pythonCommand) {
        & $pythonCommand.Source -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" 2>$null
        if ($LASTEXITCODE -eq 0) {
            return $pythonCommand.Source
        }
    }
    throw '找不到 Python。请先以管理员身份运行 Setup-AirsideBypass.ps1 创建 .venv。'
}

function Test-LocalServerHealth {
    try {
        $irmCommand = Get-Command Invoke-RestMethod
        $healthParameters = @{
            Uri = 'https://account.airsideatc.com/health'
            UseBasicParsing = $true
        }
        if ($irmCommand.Parameters.ContainsKey('NoProxy')) {
            $healthParameters.NoProxy = $true
        }
        if ($irmCommand.Parameters.ContainsKey('ConnectionTimeoutSeconds')) {
            $healthParameters.ConnectionTimeoutSeconds = 5
        } elseif ($irmCommand.Parameters.ContainsKey('TimeoutSec')) {
            # 兼容较旧的 PowerShell 7 版本。
            $healthParameters.TimeoutSec = 5
        }
        $health = Invoke-RestMethod @healthParameters
        return ($health.ok -eq $true -and $health.service -eq 'airside-local')
    } catch {
        return $false
    }
}

function Test-Port443 {
    return [bool](Get-NetTCPConnection -State Listen -LocalPort 443 -ErrorAction SilentlyContinue)
}

function Test-Prerequisites {
    $required = @($caCrt, $serverCrt, $serverKey, $serverScript, $baseLicence)
    $missing = @($required | Where-Object { -not (Test-Path -LiteralPath $_) })
    if ($missing.Count -gt 0) {
        throw ("本地环境尚未初始化，缺少：`n  " + ($missing -join "`n  ") +
            "`n请先以管理员身份运行 Setup-AirsideBypass.ps1。")
    }

    $caThumbprint = ([System.Security.Cryptography.X509Certificates.X509Certificate2]::new($caCrt)).Thumbprint
    $trusted = (Test-Path -LiteralPath "Cert:\LocalMachine\Root\$caThumbprint") -or
        (Test-Path -LiteralPath "Cert:\CurrentUser\Root\$caThumbprint")
    if (-not $trusted) {
        throw "本地 CA 尚未安装到受信任根存储区。请以管理员身份运行 Setup-AirsideBypass.ps1。"
    }

    $hostsPath = Join-Path $env:WINDIR 'System32\drivers\etc\hosts'
    $mappingPattern = '^\s*127\.0\.0\.1\s+account\.airsideatc\.com(\s|$)'
    $mapped = @(Get-Content -LiteralPath $hostsPath | Where-Object {
        $_ -notmatch '^\s*#' -and $_ -match $mappingPattern
    })
    if ($mapped.Count -eq 0) {
        throw "hosts 中缺少 account.airsideatc.com -> 127.0.0.1 映射。请以管理员身份运行 Setup-AirsideBypass.ps1。"
    }
}

function Start-LocalServer {
    if (Test-Port443) {
        if (Test-LocalServerHealth) {
            Write-Host '本地伪服务器已经在 443 端口运行。'
            return
        }
        throw '443 端口已被其它程序占用，且不是 Airside 本地伪服务器。请先停止占用该端口的程序。'
    }

    $python = Get-RepoPython
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    $stdout = Join-Path $logDir 'fake_server_stdout.log'
    $stderr = Join-Path $logDir 'fake_server_stderr.log'
    $process = Start-Process -FilePath $python `
        -ArgumentList @('-X', 'utf8', 'server\fake_airside_server.py') `
        -WorkingDirectory $root `
        -WindowStyle Hidden `
        -RedirectStandardOutput $stdout `
        -RedirectStandardError $stderr `
        -PassThru
    Set-Content -LiteralPath $pidFile -Value $process.Id -Encoding ASCII

    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Milliseconds 200
        if (Test-LocalServerHealth) {
            Write-Host "本地伪服务器已启动（PID $($process.Id)）。"
            return
        }
    }

    if (Test-Path -LiteralPath $stderr) {
        Get-Content -LiteralPath $stderr -ErrorAction SilentlyContinue |
            Select-Object -Last 15 |
            ForEach-Object { Write-Host $_ }
    }
    throw '本地伪服务器未能通过健康检查。请查看 local\logs\fake_server_stderr.log。'
}

Test-Prerequisites
Start-LocalServer

if ($ServerOnly) {
    exit 0
}

$launcher = Join-Path $InstallDir 'AirsideLauncher.exe'
if (-not (Test-Path -LiteralPath $launcher)) {
    throw "找不到 AirsideLauncher.exe：$launcher"
}

# 如果存在安装阶段的构建产物，核对一下当前安装目录是否仍是补丁版本。
$builtSim = Join-Path $localDir 'build\Airside.exe'
$builtLauncher = Join-Path $localDir 'build\AirsideLauncher.exe'
$installedSim = Join-Path $InstallDir 'Airside.exe'
if ((Test-Path -LiteralPath $builtSim) -and (Test-Path -LiteralPath $installedSim)) {
    $builtHash = (Get-FileHash -LiteralPath $builtSim -Algorithm SHA256).Hash
    $installedHash = (Get-FileHash -LiteralPath $installedSim -Algorithm SHA256).Hash
    if ($builtHash -ne $installedHash) {
        Write-Warning '安装目录中的 Airside.exe 与本地补丁版本不一致，可能被更新覆盖。建议重新运行 Setup-AirsideBypass.ps1。'
    }
}
if ((Test-Path -LiteralPath $builtLauncher) -and (Test-Path -LiteralPath $launcher)) {
    $builtHash = (Get-FileHash -LiteralPath $builtLauncher -Algorithm SHA256).Hash
    $installedHash = (Get-FileHash -LiteralPath $launcher -Algorithm SHA256).Hash
    if ($builtHash -ne $installedHash) {
        Write-Warning '安装目录中的 AirsideLauncher.exe 与本地补丁版本不一致，可能被更新覆盖。建议重新运行 Setup-AirsideBypass.ps1。'
    }
}

$running = @(Get-Process -Name Airside, AirsideLauncher -ErrorAction SilentlyContinue)
if ($running.Count -eq 0) {
    Start-Process -FilePath $launcher -WorkingDirectory $InstallDir
    Write-Host '已启动 AirsideLauncher。'
} else {
    Write-Host 'Airside 或 AirsideLauncher 已经在运行。'
}
