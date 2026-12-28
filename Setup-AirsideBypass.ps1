#requires -Version 7.0
<#
.SYNOPSIS
    安装 Airside 试用期绕过所需的补丁二进制、本地 CA 和 hosts 映射。

.DESCRIPTION
    首次使用请在已经安装并至少正常启动过一次 Airside 的本机上运行本脚本。
    脚本会备份原始可执行文件和当前许可证，生成补丁版 Airside.exe /
    AirsideLauncher.exe，生成本地 HTTPS 证书，并配置 hosts 与受信任根证书。

    默认路径：
      安装目录：%LOCALAPPDATA%\Airside
      数据目录：%APPDATA%\Airside

    需要 PowerShell 7。会修改受信任根证书和 hosts，因此需要管理员权限；若当前
    不是管理员，脚本会自动请求提权。

.PARAMETER InstallDir
    Airside 安装目录。

.PARAMETER DataDir
    Airside 数据目录（包含 licence.json）。

.PARAMETER SkipNetworkSetup
    跳过受信任根证书和 hosts 修改。仅用于测试或由用户自行管理系统配置。

.PARAMETER SkipProcessStop
    不结束正在运行的 Airside/AirsideLauncher/本地伪服务器。仅用于测试。
#>
param(
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'Airside'),
    [string]$DataDir = (Join-Path $env:APPDATA 'Airside'),
    [switch]$SkipNetworkSetup,
    [switch]$SkipProcessStop
)

$ErrorActionPreference = 'Stop'
# Windows Terminal / PowerShell 7 有时把控制台输出编码设为 UTF-8，而 Python
# 管道模式默认跟随系统 ANSI 代码页。这里对齐编码，避免中文输出乱码。
if ([Console]::OutputEncoding.CodePage -eq 65001) {
    $env:PYTHONUTF8 = '1'
}

$root = $PSScriptRoot
$localDir = Join-Path $root 'local'
$backupDir = Join-Path $localDir 'backup'
$decryptDir = Join-Path $localDir 'decrypted'
$buildDir = Join-Path $localDir 'build'
$certDir = Join-Path $localDir 'certs'
$logDir = Join-Path $localDir 'logs'
$venvDir = Join-Path $root '.venv'
$venvPython = Join-Path $venvDir 'Scripts\python.exe'
$requirements = Join-Path $root 'requirements.txt'

# 本工具当前只支持 Airside 0.9.0.0 / AirsideLauncher 0.9.0.1。
# 原始文件哈希用于防止把“已经打过补丁”的程序误当成备份。
$expectedSimHash = '24A56B1822D649C123A64466ABC8457173D6138FF5F8232BD2FC1B2A34851A3B'
$expectedLauncherHash = '6E931E3DA0DCBA582A4DE481685DAFBA4BDFA39BB443184F100C9A90891E733F'

function Test-IsAdministrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = [Security.Principal.WindowsPrincipal]::new($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Get-Sha256 {
    param([Parameter(Mandatory = $true)][string]$Path)
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
}

function Invoke-PythonScript {
    param(
        [Parameter(Mandatory = $true)][string]$Python,
        [Parameter(Mandatory = $true)][string]$ScriptPath,
        [string[]]$ScriptArgs = @()
    )
    & $Python $ScriptPath @ScriptArgs
    if ($LASTEXITCODE -ne 0) {
        throw "Python 脚本执行失败（退出码 $LASTEXITCODE）：$ScriptPath"
    }
}

function Stop-FakeAirsideServer {
    $pidFile = Join-Path $localDir 'fake_airside_server.pid'
    if (Test-Path -LiteralPath $pidFile) {
        $rawPid = Get-Content -LiteralPath $pidFile -ErrorAction SilentlyContinue |
            Select-Object -First 1
        if ($rawPid -match '^\d+$') {
            $process = Get-CimInstance Win32_Process -Filter "ProcessId=$rawPid" -ErrorAction SilentlyContinue
            if ($process -and $process.CommandLine -like '*fake_airside_server.py*') {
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
}

function Enable-Elevation {
    param(
        [bool]$PassInstallDir,
        [bool]$PassDataDir
    )
    # 如果当前不是管理员且没有跳过系统网络配置，则用管理员身份重新启动本脚本。
    $argumentList = @(
        '-NoProfile',
        '-ExecutionPolicy',
        'Bypass',
        '-File',
        "`"$PSCommandPath`""
    )
    if ($PassInstallDir) {
        $argumentList += @('-InstallDir', "`"$InstallDir`"")
    }
    if ($PassDataDir) {
        $argumentList += @('-DataDir', "`"$DataDir`"")
    }
    if ($SkipProcessStop) {
        $argumentList += '-SkipProcessStop'
    }

    $process = Start-Process -FilePath (Get-Process -Id $PID).Path `
        -Verb RunAs -ArgumentList $argumentList -PassThru -Wait
    exit $process.ExitCode
}

if (-not $SkipNetworkSetup -and -not (Test-IsAdministrator)) {
    Enable-Elevation `
        -PassInstallDir ($PSBoundParameters.ContainsKey('InstallDir')) `
        -PassDataDir ($PSBoundParameters.ContainsKey('DataDir'))
}

if (-not (Test-Path -LiteralPath $InstallDir)) {
    throw "找不到 Airside 安装目录：$InstallDir"
}
$installedSim = Join-Path $InstallDir 'Airside.exe'
$installedLauncher = Join-Path $InstallDir 'AirsideLauncher.exe'
$installedLicence = Join-Path $DataDir 'licence.json'
if (-not (Test-Path -LiteralPath $installedSim) -or -not (Test-Path -LiteralPath $installedLauncher)) {
    throw "在 $InstallDir 中找不到 Airside.exe 或 AirsideLauncher.exe。请先安装 Airside。"
}
if (-not (Test-Path -LiteralPath $installedLicence)) {
    throw "找不到 $installedLicence。请先正常启动一次 Airside，让它生成许可证文件，然后再运行本脚本。"
}

foreach ($dir in @($localDir, $backupDir, $decryptDir, $buildDir, $certDir, $logDir)) {
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
}

if (-not $SkipProcessStop) {
    Write-Host '[1/7] 停止正在运行的 Airside 相关进程...'
    Get-Process -Name Airside, AirsideLauncher -ErrorAction SilentlyContinue |
        Stop-Process -Force -ErrorAction SilentlyContinue
    Stop-FakeAirsideServer
    Start-Sleep -Milliseconds 700
} else {
    Write-Host '[1/7] 已跳过停止进程（-SkipProcessStop）。'
}

Write-Host '[2/7] 检查版本并备份原始文件...'
$simBackup = Join-Path $backupDir 'Airside.exe.orig'
$launcherBackup = Join-Path $backupDir 'AirsideLauncher.exe.orig'
$licenceBackup = Join-Path $backupDir 'licence.json.orig'

if (-not (Test-Path -LiteralPath $simBackup)) {
    $installedHash = Get-Sha256 $installedSim
    if ($installedHash -ne $expectedSimHash) {
        throw "安装目录中的 Airside.exe 不是受支持的原始版本（SHA256=$installedHash）。本工具当前只支持 Airside 0.9.0.0。"
    }
    Copy-Item -LiteralPath $installedSim -Destination $simBackup
    Write-Host "已备份原始 Airside.exe -> $simBackup"
} else {
    $backupHash = Get-Sha256 $simBackup
    if ($backupHash -ne $expectedSimHash) {
        throw "备份 $simBackup 与受支持的 Airside 0.9.0.0 不匹配（SHA256=$backupHash）。请恢复原始备份后重试。"
    }
}

if (-not (Test-Path -LiteralPath $launcherBackup)) {
    $installedHash = Get-Sha256 $installedLauncher
    if ($installedHash -ne $expectedLauncherHash) {
        throw "安装目录中的 AirsideLauncher.exe 不是受支持的原始版本（SHA256=$installedHash）。本工具当前只支持启动器 0.9.0.1。"
    }
    Copy-Item -LiteralPath $installedLauncher -Destination $launcherBackup
    Write-Host "已备份原始 AirsideLauncher.exe -> $launcherBackup"
} else {
    $backupHash = Get-Sha256 $launcherBackup
    if ($backupHash -ne $expectedLauncherHash) {
        throw "备份 $launcherBackup 与受支持的 AirsideLauncher 0.9.0.1 不匹配（SHA256=$backupHash）。请恢复原始备份后重试。"
    }
}

if (-not (Test-Path -LiteralPath $licenceBackup)) {
    Copy-Item -LiteralPath $installedLicence -Destination $licenceBackup
    Write-Host "已备份当前许可证 -> $licenceBackup"
}

Write-Host '[3/7] 解密许可证（DPAPI，当前 Windows 用户）...'
Add-Type -AssemblyName System.Security
$magic = [Text.Encoding]::ASCII.GetBytes("AIRSIDE-LOCAL/1`n")
$rawLicence = [IO.File]::ReadAllBytes($licenceBackup)
if ($rawLicence.Length -lt $magic.Length) {
    throw "许可证备份太短，无法解析：$licenceBackup"
}
for ($i = 0; $i -lt $magic.Length; $i++) {
    if ($rawLicence[$i] -ne $magic[$i]) {
        throw "许可证备份不是 AIRSIDE-LOCAL/1 格式：$licenceBackup"
    }
}
$blob = [byte[]]::new($rawLicence.Length - $magic.Length)
[Array]::Copy($rawLicence, $magic.Length, $blob, 0, $blob.Length)
$entropy = [Text.Encoding]::UTF8.GetBytes('airside, kept for itself: the licence')
try {
    $plainLicence = [System.Security.Cryptography.ProtectedData]::Unprotect(
        $blob,
        $entropy,
        [System.Security.Cryptography.DataProtectionScope]::CurrentUser
    )
} catch {
    throw "无法解密许可证备份。请确认使用运行 Airside 的同一个 Windows 用户执行本脚本：$($_.Exception.Message)"
}
$decryptedLicence = Join-Path $decryptDir 'licence.json.dec'
[IO.File]::WriteAllBytes($decryptedLicence, $plainLicence)
$licenceObject = Get-Content -LiteralPath $decryptedLicence -Raw -Encoding utf8 | ConvertFrom-Json
if (-not $licenceObject.licence -or -not $licenceObject.machine -or -not $licenceObject.blob) {
    throw "解密后的许可证缺少 licence/machine/blob 字段：$decryptedLicence"
}
Write-Host "已写入 $decryptedLicence"

Write-Host '[4/7] 准备 Python 环境...'
$uvCommand = Get-Command uv -ErrorAction SilentlyContinue
if (-not (Test-Path -LiteralPath $venvPython)) {
    if ($uvCommand) {
        Write-Host '正在用 uv 创建 .venv...'
        & $uvCommand.Source venv $venvDir
        if ($LASTEXITCODE -ne 0) { throw 'uv venv 创建虚拟环境失败。' }
    } else {
        $pythonCommand = Get-Command python.exe -ErrorAction SilentlyContinue
        if ($pythonCommand) {
            # 排除 Microsoft Store 的 python.exe 占位程序（实际不能运行）。
            & $pythonCommand.Source -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" 2>$null
            if ($LASTEXITCODE -ne 0) {
                $pythonCommand = $null
            }
        }
        if (-not $pythonCommand) {
            throw '未找到 Python 3.11+（python.exe）或 uv。请先安装 Python 或 uv 后重试。'
        }
        Write-Host '正在创建 .venv...'
        & $pythonCommand.Source -m venv $venvDir
        if ($LASTEXITCODE -ne 0) { throw 'python -m venv 创建虚拟环境失败。' }
    }
}

& $venvPython -c "import dnfile, cryptography" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host '正在安装 Python 依赖（首次运行需要联网）...'
    if ($uvCommand) {
        & $uvCommand.Source pip install --python $venvPython -r $requirements
    } else {
        & $venvPython -m pip install -r $requirements
    }
    if ($LASTEXITCODE -ne 0) { throw '安装 Python 依赖失败。' }
}

Write-Host '[5/7] 提取 BouncyCastle 并生成补丁版二进制...'
$extractSimDir = Join-Path $buildDir 'extracted_sim'
$extractLauncherDir = Join-Path $buildDir 'extracted_launcher'
foreach ($dir in @($extractSimDir, $extractLauncherDir)) {
    if (Test-Path -LiteralPath $dir) {
        Remove-Item -LiteralPath $dir -Recurse -Force
    }
}

Invoke-PythonScript -Python $venvPython `
    -ScriptPath (Join-Path $root 'tools\extract_bundle.py') `
    -ScriptArgs @($simBackup, $extractSimDir, '--only', 'BouncyCastle.Cryptography.dll')
Invoke-PythonScript -Python $venvPython `
    -ScriptPath (Join-Path $root 'tools\extract_bundle.py') `
    -ScriptArgs @($launcherBackup, $extractLauncherDir, '--only', 'BouncyCastle.Cryptography.dll')

$simBcOriginal = Join-Path $extractSimDir 'files\BouncyCastle.Cryptography.dll'
$launcherBcOriginal = Join-Path $extractLauncherDir 'files\BouncyCastle.Cryptography.dll'
if (-not (Test-Path -LiteralPath $simBcOriginal) -or -not (Test-Path -LiteralPath $launcherBcOriginal)) {
    throw '从单文件包中提取 BouncyCastle 失败。'
}
$simBcHash = Get-Sha256 $simBcOriginal
$launcherBcHash = Get-Sha256 $launcherBcOriginal
if ($simBcHash -ne $launcherBcHash) {
    throw '模拟器与启动器中的 BouncyCastle 版本不一致，拒绝继续。'
}

$patchedBc = Join-Path $buildDir 'BouncyCastle.Cryptography.dll'
$patchedSim = Join-Path $buildDir 'Airside.exe'
$patchedLauncher = Join-Path $buildDir 'AirsideLauncher.exe'

Invoke-PythonScript -Python $venvPython `
    -ScriptPath (Join-Path $root 'tools\patch_ed25519.py') `
    -ScriptArgs @($simBcOriginal, $patchedBc)
Invoke-PythonScript -Python $venvPython `
    -ScriptPath (Join-Path $root 'tools\patch_airside_bundle.py') `
    -ScriptArgs @(
        '--input', $simBackup,
        '--manifest', (Join-Path $extractSimDir 'manifest.json'),
        '--patched-bc', $patchedBc,
        '--output', $patchedSim
    )
Invoke-PythonScript -Python $venvPython `
    -ScriptPath (Join-Path $root 'tools\repack_launcher_bc.py') `
    -ScriptArgs @(
        '--input', $launcherBackup,
        '--patched-bc', $patchedBc,
        '--output', $patchedLauncher,
        '--expected-original', $launcherBcOriginal
    )

$patchedSimHash = Get-Sha256 $patchedSim
$patchedLauncherHash = Get-Sha256 $patchedLauncher
if ($patchedSimHash -eq $expectedSimHash -or $patchedLauncherHash -eq $expectedLauncherHash) {
    throw '补丁输出与原始文件哈希相同，补丁可能没有生效。'
}

Write-Host '正在安装补丁版可执行文件...'
foreach ($target in @($installedSim, $installedLauncher)) {
    if (Test-Path -LiteralPath $target) {
        try { (Get-Item -LiteralPath $target).IsReadOnly = $false } catch { }
    }
}
Copy-Item -LiteralPath $patchedSim -Destination $installedSim -Force
Copy-Item -LiteralPath $patchedLauncher -Destination $installedLauncher -Force
if ((Get-Sha256 $installedSim) -ne $patchedSimHash -or
    (Get-Sha256 $installedLauncher) -ne $patchedLauncherHash) {
    throw '补丁版可执行文件复制后哈希不一致。'
}
Write-Host "Airside.exe         SHA256=$patchedSimHash"
Write-Host "AirsideLauncher.exe SHA256=$patchedLauncherHash"

Write-Host '[6/7] 准备本地 HTTPS 证书...'
$certFiles = @(
    (Join-Path $certDir 'ca.key'),
    (Join-Path $certDir 'ca.crt'),
    (Join-Path $certDir 'server.key'),
    (Join-Path $certDir 'server.crt')
)
$missingCerts = @($certFiles | Where-Object { -not (Test-Path -LiteralPath $_) })
if ($missingCerts.Count -gt 0) {
    $certArgs = @('--out', $certDir)
    if (@($certFiles | Where-Object { Test-Path -LiteralPath $_ }).Count -gt 0) {
        $certArgs += '--force'
    }
    Invoke-PythonScript -Python $venvPython `
        -ScriptPath (Join-Path $root 'server\make_fake_server_certs.py') `
        -ScriptArgs $certArgs
} else {
    Write-Host '检测到已有证书，继续使用 local\certs 下的现有文件。'
}

Write-Host '[7/7] 配置本机信任和 hosts...'
if ($SkipNetworkSetup) {
    Write-Warning '已指定 -SkipNetworkSetup，跳过受信任根证书和 hosts 修改。'
} else {
    $caCrt = Join-Path $certDir 'ca.crt'
    $caCert = [System.Security.Cryptography.X509Certificates.X509Certificate2]::new($caCrt)
    $caThumbprint = $caCert.Thumbprint

    if (-not (Test-Path -LiteralPath "Cert:\LocalMachine\Root\$caThumbprint")) {
        Import-Certificate -FilePath $caCrt -CertStoreLocation 'Cert:\LocalMachine\Root' | Out-Null
        Write-Host "已安装本地 CA：$caThumbprint"
    } else {
        Write-Host "本地 CA 已受信任：$caThumbprint"
    }

    # 清理以前生成的 Airside Local CA，避免受信任根里积累多个旧证书。
    Get-ChildItem Cert:\LocalMachine\Root -ErrorAction SilentlyContinue |
        Where-Object {
            $_.Subject -like '*CN=Airside Local CA*' -and
            $_.Thumbprint -ne $caThumbprint
        } |
        ForEach-Object {
            Remove-Item -LiteralPath ("Cert:\LocalMachine\Root\" + $_.Thumbprint) -Force -ErrorAction SilentlyContinue
            Write-Host "已移除旧的 Airside Local CA：$($_.Thumbprint)"
        }

    $hostsPath = Join-Path $env:WINDIR 'System32\drivers\etc\hosts'
    $hostsBackup = Join-Path $backupDir 'hosts.orig'
    if (-not (Test-Path -LiteralPath $hostsBackup)) {
        # 备份时顺手去掉本工具自己的映射，确保卸载时能恢复到干净状态。
        $cleanLines = Get-Content -LiteralPath $hostsPath |
            Where-Object {
                $_ -notmatch '^\s*127\.0\.0\.1\s+account\.airsideatc\.com(\s|$)' -and
                $_ -notmatch '^# Airside trial bypass\s*$'
            }
        Set-Content -LiteralPath $hostsBackup -Value $cleanLines -Encoding ASCII
    }

    $hostsLines = @(Get-Content -LiteralPath $hostsPath)
    $mappingPattern = '^\s*127\.0\.0\.1\s+account\.airsideatc\.com(\s|$)'
    $conflicts = @($hostsLines | Where-Object {
        $_ -notmatch '^\s*#' -and
        $_ -match 'account\.airsideatc\.com' -and
        $_ -notmatch $mappingPattern
    })
    if ($conflicts.Count -gt 0) {
        throw ("hosts 中已存在指向其他地址的 account.airsideatc.com 记录，请先手动处理：`n" +
            ($conflicts -join [Environment]::NewLine))
    }
    if (-not @($hostsLines | Where-Object { $_ -match $mappingPattern }).Count) {
        Add-Content -LiteralPath $hostsPath -Value @(
            '',
            '# Airside trial bypass',
            '127.0.0.1 account.airsideatc.com'
        ) -Encoding ASCII
        Write-Host '已添加 hosts 映射：account.airsideatc.com -> 127.0.0.1'
    } else {
        Write-Host 'hosts 映射已存在。'
    }
    ipconfig /flushdns | Out-Null
}

Write-Host ''
Write-Host 'Setup 完成。'
Write-Host '下一步：双击 Start-AirsideBypass.cmd，进入 ATC 页面后点击 START。'
Write-Host '如需还原：以管理员身份运行 Uninstall-AirsideBypass.ps1。'
