<#
.SYNOPSIS
    CapsWriter-Offline Windows 一键配置与启动脚本（兼容 Windows PowerShell 5.1 与 PowerShell 7+）。

.DESCRIPTION
    在新环境中克隆仓库或解压便携包后，直接运行 .\start-windows.ps1 即可自动完成：
      1. 检查并在缺失时下载、校验并解压官方 Windows 运行环境；
      2. 检查并在缺失时下载/续传 Qwen3-ASR 与 Qwen3-4B 模型权重；
      3. 启动本地服务端并等待端口就绪；
      4. 启动客户端（已运行时跳过重复启动）。

.EXAMPLE
    .\start-windows.ps1
    .\start-windows.ps1 status
    .\start-windows.ps1 restart
    .\start-windows.ps1 stop
    .\start-windows.ps1 setup -Source github
    powershell -ExecutionPolicy Bypass -File .\start-windows.ps1
#>

[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet('start', 'stop', 'restart', 'status', 'setup')]
    [string]$Action = 'start',

    [ValidateSet('all', 'asr', 'correction')]
    [string]$Models = 'all',

    [ValidateSet('auto', 'modelscope', 'huggingface', 'github')]
    [string]$Source = 'auto',

    [switch]$SkipModels,
    [switch]$ServerOnly,
    [switch]$ClientOnly,
    [switch]$Hidden,
    [int]$WaitSeconds = 90
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$RootDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ServerExe = Join-Path $RootDir 'start_server.exe'
$ClientExe = Join-Path $RootDir 'start_client.exe'
$InternalDir = Join-Path $RootDir 'internal'
$VulkanDll = Join-Path $RootDir 'core\server\engines\llama\bin\ggml-vulkan.dll'
$WeightsFile = Join-Path $RootDir 'core\tools\weights.json'
$ClientConfigFile = Join-Path $RootDir 'config_client.py'
$ServerConfigFile = Join-Path $RootDir 'config_server.py'

$RuntimeZipName = 'CapsWriter-Offline-20260914.zip'
$RuntimeUrl = "https://github.com/HaujetZhao/CapsWriter-Offline/releases/download/v2.6/$RuntimeZipName"
$RuntimeSha256 = '40A46100E2B221ED487D85AA923A38F8F722090BF1FA86975B701BACEAFBB6F4'


function Get-EndpointConfig {
    $addr = '127.0.0.1'
    $port = 6016
    if (Test-Path -LiteralPath $ClientConfigFile) {
        $raw = Get-Content -LiteralPath $ClientConfigFile -Raw -Encoding UTF8
        $addrMatch = [regex]::Match($raw, '(?m)^\s*addr\s*=\s*[''"]([^''"]+)[''"]')
        if ($addrMatch.Success) {
            $addr = $addrMatch.Groups[1].Value.Trim()
        }
        $portMatch = [regex]::Match($raw, '(?m)^\s*port\s*=\s*[''"]?(\d+)[''"]?')
        if ($portMatch.Success) {
            $port = [int]$portMatch.Groups[1].Value
        }
    }
    $isLocal = ($addr -in @('127.0.0.1', 'localhost', '::1', '0.0.0.0'))
    $probeHost = $addr
    if ($addr -eq '0.0.0.0') {
        $probeHost = '127.0.0.1'
    }
    return [PSCustomObject]@{
        Addr      = $addr
        ProbeHost = $probeHost
        Port      = $port
        IsLocal   = $isLocal
    }
}


function Test-TcpPort {
    param(
        [string]$TargetHost,
        [int]$Port,
        [int]$TimeoutMs = 300
    )
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $async = $client.BeginConnect($TargetHost, $Port, $null, $null)
        if (-not $async.AsyncWaitHandle.WaitOne($TimeoutMs, $false)) {
            return $false
        }
        $client.EndConnect($async)
        return $true
    } catch {
        return $false
    } finally {
        $client.Dispose()
    }
}


function Get-RepoProcesses {
    param(
        [string]$ExePath
    )
    if (-not (Test-Path -LiteralPath $ExePath)) {
        return @()
    }
    $resolved = (Resolve-Path -LiteralPath $ExePath).Path
    $exeName = Split-Path -Leaf $resolved
    $matches = @()
    try {
        $procs = @(Get-CimInstance -ClassName Win32_Process -Filter ("Name = '{0}'" -f $exeName.Replace("'", "''")))
        foreach ($p in $procs) {
            if ($null -ne $p.ExecutablePath -and [string]::Equals($p.ExecutablePath, $resolved, [System.StringComparison]::OrdinalIgnoreCase)) {
                $matches += $p
            }
        }
    } catch {
        $procs = @(Get-Process -Name ([System.IO.Path]::GetFileNameWithoutExtension($exeName)) -ErrorAction SilentlyContinue)
        foreach ($p in $procs) {
            try {
                if ($null -ne $p.Path -and [string]::Equals($p.Path, $resolved, [System.StringComparison]::OrdinalIgnoreCase)) {
                    $matches += [PSCustomObject]@{
                        ProcessId      = $p.Id
                        ExecutablePath = $p.Path
                    }
                }
            } catch {
                # 忽略无权读取路径的进程
            }
        }
    }
    return @($matches)
}


function Stop-RepoExecutable {
    param(
        [string]$ExePath,
        [string]$Label
    )
    $procs = @(Get-RepoProcesses -ExePath $ExePath)
    if ($procs.Count -eq 0) {
        Write-Host "$Label 未在运行"
        return
    }
    foreach ($p in $procs) {
        try {
            $procObj = Get-Process -Id $p.ProcessId -ErrorAction SilentlyContinue
            if ($null -ne $procObj) {
                if ($procObj.MainWindowHandle -ne [IntPtr]::Zero) {
                    [void]$procObj.CloseMainWindow()
                }
            }
        } catch {
            # 忽略已退出的进程
        }
    }
    $deadline = (Get-Date).AddSeconds(3)
    while ((Get-Date) -lt $deadline) {
        if (@(Get-RepoProcesses -ExePath $ExePath).Count -eq 0) {
            Write-Host "已停止 $Label"
            return
        }
        Start-Sleep -Milliseconds 150
    }
    foreach ($p in @(Get-RepoProcesses -ExePath $ExePath)) {
        try {
            Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
        } catch {
            # 忽略已退出的进程
        }
    }
    $deadline = (Get-Date).AddSeconds(3)
    while ((Get-Date) -lt $deadline) {
        if (@(Get-RepoProcesses -ExePath $ExePath).Count -eq 0) {
            break
        }
        Start-Sleep -Milliseconds 150
    }
    Write-Host "已停止 $Label"
}


function Test-RuntimeReady {
    return (
        (Test-Path -LiteralPath $ServerExe) -and
        (Test-Path -LiteralPath $ClientExe) -and
        (Test-Path -LiteralPath $InternalDir) -and
        (Test-Path -LiteralPath $VulkanDll)
    )
}


function Install-WindowsRuntime {
    if (Test-RuntimeReady) {
        return
    }
    Write-Host '==> [1/2] 检测到缺少 Windows 运行环境，正在下载官方运行包...'
    $zipPath = Join-Path $RootDir $RuntimeZipName
    $partialPath = "$zipPath.partial"

    if (-not (Test-Path -LiteralPath $zipPath)) {
        $curl = Get-Command 'curl.exe' -ErrorAction SilentlyContinue
        if ($null -ne $curl) {
            & $curl.Source --fail --location --retry 3 --continue-at - -o $partialPath $RuntimeUrl
            if ($LASTEXITCODE -ne 0) {
                throw "下载 Windows 运行包失败 (curl 退出码: $LASTEXITCODE)。可重新运行脚本断点续传。"
            }
        } else {
            Invoke-WebRequest -Uri $RuntimeUrl -OutFile $partialPath -UseBasicParsing
        }
        Move-Item -LiteralPath $partialPath -Destination $zipPath -Force
    }

    $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $zipPath).Hash
    if (-not [string]::Equals($hash, $RuntimeSha256, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "运行包 SHA-256 校验失败（实际: $hash）。请删除 $zipPath 后重试。"
    }

    $tar = Get-Command 'tar.exe' -ErrorAction SilentlyContinue
    if ($null -eq $tar) {
        throw '未找到 tar.exe，请确保使用 Windows 10 1803 / Windows 11 或手动运行 setup-windows.cmd。'
    }

    Push-Location -LiteralPath $RootDir
    try {
        & $tar.Source -xf $zipPath --strip-components 1 `
            'CapsWriter-Offline/internal' `
            'CapsWriter-Offline/core/server/engines/llama/bin' `
            'CapsWriter-Offline/start_client.exe' `
            'CapsWriter-Offline/start_server.exe'
        if ($LASTEXITCODE -ne 0) {
            throw "解压 Windows 运行包失败 (tar 退出码: $LASTEXITCODE)。请先关闭已运行的程序后重试。"
        }
    } finally {
        Pop-Location
    }

    if (-not (Test-RuntimeReady)) {
        throw '运行环境解压后文件仍不完整，请关闭占用进程并重试。'
    }
    Write-Host '    运行环境校验并安装完成'
}


function Get-ServerModelType {
    if (Test-Path -LiteralPath $ServerConfigFile) {
        $raw = Get-Content -LiteralPath $ServerConfigFile -Raw -Encoding UTF8
        $m = [regex]::Match($raw, '(?m)^\s*model_type\s*=\s*[''"]([^''"]+)[''"]')
        if ($m.Success) {
            return $m.Groups[1].Value.Trim().ToLowerInvariant()
        }
    }
    return 'qwen_asr'
}


function Test-ModelsReady {
    param(
        [string]$Role
    )
    if ((Get-ServerModelType) -ne 'qwen_asr') {
        return $true
    }
    if (-not (Test-Path -LiteralPath $WeightsFile)) {
        return $true
    }
    $manifest = Get-Content -LiteralPath $WeightsFile -Raw -Encoding UTF8 | ConvertFrom-Json
    foreach ($item in @($manifest.files)) {
        if ($Role -ne 'all' -and $item.role -ne $Role) {
            continue
        }
        $relPath = ($item.path -replace '/', '\')
        $fullPath = Join-Path $RootDir $relPath
        if (-not (Test-Path -LiteralPath $fullPath)) {
            return $false
        }
        $fileSize = (Get-Item -LiteralPath $fullPath).Length
        if ($fileSize -ne [int64]$item.size) {
            return $false
        }
    }
    return $true
}


function Ensure-ModelsInstalled {
    if ($SkipModels) {
        return
    }
    if (Test-ModelsReady -Role $Models) {
        return
    }
    Write-Host "==> [2/2] 检测到缺少模型权重，正在下载并校验 ($Models, 源: $Source)..."
    Push-Location -LiteralPath $RootDir
    try {
        & $ServerExe --download-models $Models --source $Source
        if ($LASTEXITCODE -ne 0) {
            throw "模型下载未完成 (退出码: $LASTEXITCODE)。重新运行 .\start-windows.ps1 可自动断点续传。"
        }
    } finally {
        Pop-Location
    }
}


function Show-Status {
    $ep = Get-EndpointConfig
    $serverProcs = @(Get-RepoProcesses -ExePath $ServerExe)
    $clientProcs = @(Get-RepoProcesses -ExePath $ClientExe)
    $portOpen = Test-TcpPort -TargetHost $ep.ProbeHost -Port $ep.Port

    Write-Host "仓库目录  : $RootDir"
    Write-Host ("运行环境  : {0}" -f ($(if (Test-RuntimeReady) { '已就绪' } else { '未安装（运行 .\start-windows.ps1 自动安装）' })))
    Write-Host ("模型权重  : {0}" -f ($(if (Test-ModelsReady -Role $Models) { '已就绪' } else { '缺失（运行 .\start-windows.ps1 自动下载）' })))
    if ($serverProcs.Count -gt 0) {
        $pids = ($serverProcs | ForEach-Object { $_.ProcessId }) -join ', '
        $portText = if ($portOpen) { "端口 $($ep.ProbeHost):$($ep.Port) 已就绪" } else { "端口 $($ep.ProbeHost):$($ep.Port) 加载中" }
        Write-Host "服务端    : 运行中 (PID $pids) | $portText"
    } elseif ($portOpen) {
        Write-Host "服务端    : 外部/已有服务监听 $($ep.ProbeHost):$($ep.Port)"
    } else {
        Write-Host '服务端    : 未运行'
    }
    if ($clientProcs.Count -gt 0) {
        $cpids = ($clientProcs | ForEach-Object { $_.ProcessId }) -join ', '
        Write-Host "客户端    : 运行中 (PID $cpids)"
    } else {
        Write-Host '客户端    : 未运行'
    }
}


function Start-CapsWriter {
    Install-WindowsRuntime
    Ensure-ModelsInstalled

    $ep = Get-EndpointConfig
    $winStyle = if ($Hidden) { 'Hidden' } else { 'Minimized' }

    if (-not $ClientOnly) {
        if (-not $ep.IsLocal) {
            Write-Host "服务端配置为远程地址 $($ep.Addr):$($ep.Port)，跳过本地服务端启动"
        } else {
            $serverProcs = @(Get-RepoProcesses -ExePath $ServerExe)
            $portOpen = Test-TcpPort -TargetHost $ep.ProbeHost -Port $ep.Port
            if ($portOpen) {
                Write-Host "服务端已在运行 ($($ep.ProbeHost):$($ep.Port))"
            } else {
                $serverProc = $null
                if ($serverProcs.Count -eq 0) {
                    $serverProc = Start-Process -FilePath $ServerExe -WorkingDirectory $RootDir -WindowStyle $winStyle -PassThru
                    # 提前访问 Handle 以确保 Windows PowerShell 5.1 下进程退出后可读取 ExitCode
                    $null = $serverProc.Handle
                    Write-Host "正在启动服务端 (PID $($serverProc.Id))，加载模型可能需要数秒..."
                } else {
                    Write-Host '检测到服务端进程正在初始化，等待端口就绪...'
                }

                $deadline = (Get-Date).AddSeconds($WaitSeconds)
                $ready = $false
                while ((Get-Date) -lt $deadline) {
                    if (Test-TcpPort -TargetHost $ep.ProbeHost -Port $ep.Port) {
                        $ready = $true
                        break
                    }
                    if ($null -ne $serverProc -and $serverProc.HasExited) {
                        throw "服务端提前退出 (退出码: $($serverProc.ExitCode))，请检查 logs\server_latest.log。"
                    }
                    Start-Sleep -Milliseconds 500
                }
                if ($ready) {
                    Write-Host "服务端已就绪 ($($ep.ProbeHost):$($ep.Port))"
                } else {
                    Write-Warning "服务端仍在加载模型（超时 ${WaitSeconds}s），可稍后通过 .\start-windows.ps1 status 查看状态。"
                }
            }
        }
    }

    if (-not $ServerOnly) {
        $clientProcs = @(Get-RepoProcesses -ExePath $ClientExe)
        if ($clientProcs.Count -gt 0) {
            Write-Host "客户端已在运行 (PID $($clientProcs[0].ProcessId))"
        } else {
            $clientProc = Start-Process -FilePath $ClientExe -WorkingDirectory $RootDir -WindowStyle $winStyle -PassThru
            Write-Host "客户端已启动 (PID $($clientProc.Id))，按住 CapsLock / F13 / 鼠标侧键 X2 即可开始听写。"
        }
    }
}


switch ($Action) {
    'status' {
        Show-Status
    }
    'setup' {
        Install-WindowsRuntime
        Ensure-ModelsInstalled
        Write-Host '配置完成，运行 .\start-windows.ps1 即可启动。'
    }
    'stop' {
        if (-not $ServerOnly) {
            Stop-RepoExecutable -ExePath $ClientExe -Label '客户端'
        }
        if (-not $ClientOnly) {
            Stop-RepoExecutable -ExePath $ServerExe -Label '服务端'
        }
    }
    'restart' {
        if (-not $ServerOnly) {
            Stop-RepoExecutable -ExePath $ClientExe -Label '客户端'
        }
        if (-not $ClientOnly) {
            Stop-RepoExecutable -ExePath $ServerExe -Label '服务端'
        }
        Start-CapsWriter
    }
    'start' {
        Start-CapsWriter
    }
}
