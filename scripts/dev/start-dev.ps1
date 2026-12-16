[CmdletBinding()]
param(
    [switch]$NoBrowser,
    [int]$DockerWaitSeconds = 180,
    [int]$ServiceWaitSeconds = 120
)

$ErrorActionPreference = 'Stop'
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = (Resolve-Path (Join-Path $scriptDir '..\..')).Path
Set-Location $root

function Write-Step([string]$Text) {
    Write-Host ''
    Write-Host "==> $Text" -ForegroundColor Cyan
}

function Test-PortOpen([int]$Port) {
    # 用系统监听表判断：Vite 可能只绑 IPv6/::1，TcpClient 连 127.0.0.1 会误判为空闲
    $listener = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    return [bool]$listener
}

function Test-DockerReady {
    try {
        docker info --format '{{.ServerVersion}}' 2>$null | Out-Null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    }
}

function Wait-Port([int]$Port, [int]$Seconds) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        if (Test-PortOpen $Port) { return $true }
        Start-Sleep -Seconds 1
    }
    return (Test-PortOpen $Port)
}

function Start-Frontend([string]$Name, [string]$RelativeDir, [int]$Port, [string]$LogName) {
    if (Test-PortOpen $Port) {
        Write-Host "[skip] $Name already listening on $Port" -ForegroundColor DarkGray
        return $true
    }
    $dir = Join-Path $root $RelativeDir
    if (-not (Test-Path (Join-Path $dir 'package.json'))) {
        Write-Host "[warn] $dir has no package.json, skip $Name" -ForegroundColor Yellow
        return $false
    }
    if (-not (Test-Path (Join-Path $dir 'node_modules'))) {
        Write-Host "[fail] $Name 缺少 node_modules，前台进程必然起不来" -ForegroundColor Red
        Write-Host "       先执行: cd `"$dir`"; npm install" -ForegroundColor Yellow
        return $false
    }
    $logDir = Join-Path $root 'logs'
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    $logPath = Join-Path $logDir $LogName
    $errPath = Join-Path $logDir ($LogName -replace '\.log$', '.err.log')
    Remove-Item $logPath, $errPath -Force -ErrorAction SilentlyContinue

    # 用 WMI 创建完全脱离父进程的 cmd：不继承 stdout/句柄，脚本可以立即退出，
    # 前端也不会因父终端/管道关闭而被带走（Start-Process 会继承管道导致挂起）。
    $commandLine = "cmd.exe /c npm run dev -- --port ${Port} --strictPort > `"$logPath`" 2>&1"
    Write-Host "[spawn] ${Name}: $commandLine" -ForegroundColor DarkGray
    Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
        CommandLine     = $commandLine
        CurrentDirectory = $dir
    } | Out-Null

    if (Wait-Port $Port $ServiceWaitSeconds) {
        Write-Host "[ok] $Name -> http://localhost:$Port" -ForegroundColor Green
        return $true
    }
    Write-Host "[fail] $Name did not listen on $Port, see $logPath / $errPath" -ForegroundColor Red
    foreach ($file in @($logPath, $errPath)) {
        if (Test-Path $file) {
            Write-Host "---- $file (tail) ----" -ForegroundColor DarkGray
            Get-Content $file -Tail 20 -ErrorAction SilentlyContinue | ForEach-Object { Write-Host $_ -ForegroundColor DarkGray }
        }
    }
    return $false
}

function Start-DetachedProcess([string]$Name, [string]$CommandLine, [string]$WorkDir, [string]$LogPath) {
    Write-Host "[spawn] ${Name}" -ForegroundColor DarkGray
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $LogPath) | Out-Null
    $wrapped = "cmd.exe /c $CommandLine > `"$LogPath`" 2>&1"
    Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
        CommandLine     = $wrapped
        CurrentDirectory = $WorkDir
    } | Out-Null
}

Write-Host 'CareerAgent one-click start' -ForegroundColor Cyan
Write-Host "repo: $root" -ForegroundColor DarkGray

# 0) 环境自检：缺 .env / node_modules 是一键启动失败的最常见原因
Write-Step '[check] environment'
foreach ($envFile in @('.env', 'backend\.env')) {
    if (-not (Test-Path (Join-Path $root $envFile))) {
        Write-Host "[warn] 缺少 $envFile，可从 .env.example 复制" -ForegroundColor Yellow
    }
}

# 1) Docker Desktop / daemon
Write-Step '[1/4] Docker daemon'
$dockerReady = Test-DockerReady
if (-not $dockerReady) {
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA 'Programs\DockerDesktop\Docker Desktop.exe'),
        'C:\Program Files\Docker\Docker\Docker Desktop.exe'
    )
    $exe = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $exe) {
        throw 'Docker Desktop not found. Install it or start Docker manually.'
    }
    Write-Host "starting Docker Desktop: $exe"
    Start-Process -FilePath $exe | Out-Null
    $deadline = (Get-Date).AddSeconds($DockerWaitSeconds)
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 3
        if (Test-DockerReady) { $dockerReady = $true; break }
    }
}
if (-not $dockerReady) {
    throw "Docker daemon is not ready after $DockerWaitSeconds seconds. Start Docker Desktop and retry."
}
Write-Host '[ok] Docker daemon ready' -ForegroundColor Green

# 2) Containers
Write-Step '[2/4] docker compose up -d'
docker compose up -d
if ($LASTEXITCODE -ne 0) {
    throw "docker compose up failed with exit code $LASTEXITCODE"
}

# 3) Backend health
Write-Step '[3/4] Backend health (:8002)'
$backendOk = $false
$deadline = (Get-Date).AddSeconds($ServiceWaitSeconds)
while ((Get-Date) -lt $deadline) {
    try {
        $resp = Invoke-WebRequest -Uri 'http://localhost:8002/health' -UseBasicParsing -TimeoutSec 5
        if ($resp.StatusCode -eq 200) { $backendOk = $true; break }
    } catch {
        Start-Sleep -Seconds 2
    }
}
if ($backendOk) {
    Write-Host '[ok] backend healthy' -ForegroundColor Green
} else {
    Write-Host '[warn] backend health not ready; check: docker compose logs backend' -ForegroundColor Yellow
}

# 4) Frontends
Write-Step '[4/5] Frontend dev servers'
$studentOk = Start-Frontend 'student' 'frontend\student' 5173 'dev-student.log'
$adminOk = Start-Frontend 'admin' 'frontend\admin' 5174 'dev-admin.log'

# 5) 采集 sidecar：BossHunter + 独立 Chrome + 宿主机桥接，全部由本项目一键启动
Write-Step '[5/5] Collector sidecar'
$bossHunterRoot = 'D:\code\BossHunter'
$bossHunterExe = Join-Path $bossHunterRoot '.venv\Scripts\bosshunter.exe'
$logDir = Join-Path $root 'logs'
if (Test-Path $bossHunterExe) {
    if (-not (Test-PortOpen 8686)) {
        Start-DetachedProcess 'BossHunter dashboard' "`"$bossHunterExe`" web --no-open" $bossHunterRoot (Join-Path $logDir 'bosshunter.log')
        if (Wait-Port 8686 $ServiceWaitSeconds) {
            Write-Host '[ok] BossHunter dashboard -> http://127.0.0.1:8686' -ForegroundColor Green
        } else {
            Write-Host '[warn] BossHunter did not listen on 8686' -ForegroundColor Yellow
        }
    } else {
        Write-Host '[skip] BossHunter already listening on 8686' -ForegroundColor DarkGray
    }

    $chrome = @(
        'C:\Program Files\Google\Chrome\Application\chrome.exe',
        'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
        (Join-Path $env:LOCALAPPDATA 'Google\Chrome\Application\chrome.exe')
    ) | Where-Object { Test-Path $_ } | Select-Object -First 1
    if ($chrome -and -not (Test-PortOpen 9222)) {
        $profile = Join-Path $bossHunterRoot 'chrome-profile'
        Start-Process -FilePath $chrome -ArgumentList @(
            '--remote-debugging-port=9222',
            "--user-data-dir=$profile",
            'https://www.zhipin.com'
        ) | Out-Null
        Write-Host '[ok] Chrome debug launched on 9222（首次需在窗口内登录 BOSS）' -ForegroundColor Green
    } elseif (Test-PortOpen 9222) {
        Write-Host '[skip] Chrome debug already listening on 9222' -ForegroundColor DarkGray
    } else {
        Write-Host '[warn] Chrome not found; BossHunter 无法采集' -ForegroundColor Yellow
    }

    $bridge = Join-Path $root 'backend\scripts\automation_bridge.py'
    $bridgeRunning = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like '*automation_bridge.py*' } |
        Select-Object -First 1
    if (-not $bridgeRunning -and (Test-Path $bridge)) {
        $python = (Get-Command python -ErrorAction SilentlyContinue).Source
        if ($python) {
            Start-DetachedProcess 'automation bridge' "`"$python`" `"$bridge`"" (Join-Path $root 'backend') (Join-Path $logDir 'automation-bridge.log')
            Write-Host '[ok] automation bridge started' -ForegroundColor Green
        } else {
            Write-Host '[warn] python not found; bridge not started' -ForegroundColor Yellow
        }
    }
} else {
    Write-Host '[warn] BossHunter not installed; sidebar 采集调度会不可用' -ForegroundColor Yellow
}

# 5b) BOSS 登录桥（宿主机 8766）：容器里弹不出窗口，登录窗口只能由宿主机拉起来。
# 与 BossHunter 无关，本项目自己的采集链路要用它，所以单独启动。
$loginBridge = Join-Path $root 'backend\scripts\login_bridge.py'
$loginBridgeRunning = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like '*login_bridge.py*' } |
    Select-Object -First 1
if ($loginBridgeRunning) {
    Write-Host '[skip] BOSS 登录桥已在运行 (8766)' -ForegroundColor DarkGray
} elseif (Test-Path $loginBridge) {
    $venvPython = Join-Path $root 'backend\.venv\Scripts\python.exe'
    $python = if (Test-Path $venvPython) { $venvPython } else { (Get-Command python -ErrorAction SilentlyContinue).Source }
    if ($python) {
        Start-DetachedProcess 'boss login bridge' "`"$python`" `"$loginBridge`"" (Join-Path $root 'backend') (Join-Path $logDir 'login-bridge.log')
        if (Wait-Port 8766 $ServiceWaitSeconds) {
            Write-Host '[ok] BOSS 登录桥 -> 127.0.0.1:8766（管理端点「登录 BOSS」即可弹窗）' -ForegroundColor Green
        } else {
            Write-Host '[warn] BOSS 登录桥未监听 8766，见 logs/login-bridge.log' -ForegroundColor Yellow
        }
    } else {
        Write-Host '[warn] python not found; 登录桥未启动，撞到登录墙不会自动弹窗' -ForegroundColor Yellow
    }
}

Write-Host ''
Write-Host '========== ready ==========' -ForegroundColor Cyan
Write-Host "student : http://localhost:5173/"
Write-Host "admin   : http://localhost:5174/admin/"
Write-Host 'backend : http://localhost:8002/health'
Write-Host 'logs    : logs/dev-student.log / logs/dev-admin.log'
Write-Host 'stop    : powershell -ExecutionPolicy Bypass -File scripts\dev\stop-dev.ps1'
Write-Host '===========================' -ForegroundColor Cyan

if (-not $NoBrowser -and $studentOk) {
    Start-Process 'http://localhost:5173/'
}

if (-not $studentOk) { exit 1 }
