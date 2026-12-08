# 宿主机后端环境：创建 backend\.venv 并安装项目依赖 + BossHunter（可编辑安装，作为浏览器采集的库依赖）。
# 用法：powershell -ExecutionPolicy Bypass -File scripts\dev\setup-host-backend.ps1
param(
    [string]$Python = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
    [string]$BossHunter = 'D:\code\BossHunter'
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)

# uv 的缓存与 Python 安装目录放 D 盘，不占 C 盘（未设置时才给默认值）
if (-not $env:UV_CACHE_DIR) { $env:UV_CACHE_DIR = 'D:\python\uv\cache' }
if (-not $env:UV_PYTHON_INSTALL_DIR) { $env:UV_PYTHON_INSTALL_DIR = 'D:\python\uv\python' }

if (-not (Test-Path $Python)) { throw "找不到 Python 3.12：$Python（可用 -Python 指定）" }
if (-not (Test-Path $BossHunter)) { throw "找不到 BossHunter：$BossHunter（可用 -BossHunter 指定）" }

$venv = Join-Path $root 'backend\.venv'
if (-not (Test-Path (Join-Path $venv 'Scripts\python.exe'))) {
    uv venv --python $Python $venv
}
uv pip install --python (Join-Path $venv 'Scripts\python.exe') -r (Join-Path $root 'requirements.lock.txt') -e $BossHunter
if ($LASTEXITCODE -ne 0) { throw "依赖安装失败（exit $LASTEXITCODE）" }

Write-Host '[ok] backend\.venv 就绪' -ForegroundColor Green
Write-Host '启动后端：cd backend; .\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8002'
