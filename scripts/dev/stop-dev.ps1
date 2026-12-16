[CmdletBinding()]
param(
    [int[]]$Ports = @(5173, 5174)
)

$ErrorActionPreference = 'Stop'
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = (Resolve-Path (Join-Path $scriptDir '..\..')).Path
Set-Location $root

Write-Host 'CareerAgent one-click stop' -ForegroundColor Cyan

# 采集 sidecar：只停本项目启动的 bridge / BossHunter / 调试 Chrome，不动日常浏览器
$sidecar = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
    $_.CommandLine -like '*automation_bridge.py*' -or
    $_.CommandLine -like '*login_bridge.py*' -or
    $_.CommandLine -like '*boss_login_window.py*' -or
    $_.CommandLine -like '*BossHunter*bosshunter*web*' -or
    ($_.CommandLine -like '*remote-debugging-port=9222*' -and $_.CommandLine -like '*BossHunter*chrome-profile*')
}
foreach ($proc in $sidecar) {
    Stop-Process -Id $proc.ProcessId -Force -ErrorAction SilentlyContinue
    Write-Host "[ok] stopped collector process pid=$($proc.ProcessId)" -ForegroundColor Green
}

foreach ($port in $Ports) {
    $conns = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    if (-not $conns) {
        Write-Host "[skip] no listener on $port" -ForegroundColor DarkGray
        continue
    }
    $pids = $conns | Select-Object -ExpandProperty OwningProcess -Unique
    foreach ($processId in $pids) {
        $proc = Get-Process -Id $processId -ErrorAction SilentlyContinue
        if ($proc) {
            # 只停 vite（node），避免误杀其它占用端口的程序
            if ($proc.ProcessName -eq 'node') {
                Stop-Process -Id $processId -Force -ErrorAction SilentlyContinue
                Write-Host "[ok] stopped $($proc.ProcessName) pid=$processId on $port" -ForegroundColor Green
            } else {
                Write-Host "[warn] port $port held by $($proc.ProcessName) pid=$processId, skipped" -ForegroundColor Yellow
            }
        }
    }
}

Write-Host '[..] docker compose stop' -ForegroundColor Cyan
docker compose stop
if ($LASTEXITCODE -ne 0) {
    Write-Host '[warn] docker compose stop failed (Docker may be off)' -ForegroundColor Yellow
} else {
    Write-Host '[ok] containers stopped (data kept; start again with scripts/dev/start-dev.ps1)' -ForegroundColor Green
}
