# ============================================================
# 初始化数据库（可重复执行，会清空并重建 ai_ops 库表与全部演示数据）
# 用法：在终端执行 scripts\init-db.ps1
# ============================================================
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Tools = Join-Path $Root '.runtime\tools'

function Test-Port([int]$Port) {
    return [bool](Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
}

if (-not (Test-Port 3307)) {
    Write-Host 'MySQL(3307) 未运行，调用 scripts\start-all.ps1 拉起基础环境…'
    & (Join-Path $Root 'scripts\start-all.ps1')
}

$MysqlHome = $null
$dirs = @()
if (Test-Path $Tools) { $dirs = Get-ChildItem $Tools -Directory -Filter 'mysql-*' | Sort-Object Name -Descending | ForEach-Object { $_.FullName } }
$dirs += 'C:\Program Files\MySQL\MySQL Server 8.0'
foreach ($d in $dirs) { if ($d -and (Test-Path (Join-Path $d 'bin\mysql.exe'))) { $MysqlHome = $d; break } }
if (-not $MysqlHome) { throw '未找到 mysql.exe 客户端，请检查 .runtime\tools 或本机 MySQL 安装' }

function Test-PyReady([string]$PyExe) {
    if (-not (Test-Path $PyExe)) { return $false }
    & $PyExe -c "import pymysql" 2>$null | Out-Null
    return ($LASTEXITCODE -eq 0)
}
$Python = $null
foreach ($cand in @((Join-Path $Root '.runtime\venv\Scripts\python.exe'), (Join-Path $Root '.runtime\venv-lite\Scripts\python.exe'))) {
    if (Test-PyReady $cand) { $Python = $cand; break }
}
if (-not $Python) { $Python = (Get-Command python -ErrorAction SilentlyContinue).Source }

$mysql = Join-Path $MysqlHome 'bin\mysql.exe'
$common = @('--no-defaults', '--host=127.0.0.1', '--port=3307', '--user=root', '--default-character-set=utf8mb4')
if ($env:DB_PASSWORD) { $common += "--password=$($env:DB_PASSWORD)" }

Write-Host '[1/4] 删除并重建数据库 ai_ops…'
'DROP DATABASE IF EXISTS ai_ops; CREATE DATABASE ai_ops DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci;' | & $mysql @common
if ($LASTEXITCODE -ne 0) { throw '建库失败' }

Write-Host '[2/4] 执行 sql\schema.sql…'
$schemaPath = (Join-Path $Root 'sql\schema.sql').Replace('\', '/')
& $mysql @common ai_ops "--execute=source $schemaPath"
if ($LASTEXITCODE -ne 0) { throw 'schema.sql 执行失败' }

Write-Host '[3/4] 执行 sql\seed_base.sql…'
$seedPath = (Join-Path $Root 'sql\seed_base.sql').Replace('\', '/')
& $mysql @common ai_ops "--execute=source $seedPath"
if ($LASTEXITCODE -ne 0) { throw 'seed_base.sql 执行失败' }

Write-Host '[4/4] 执行 scripts\seed_extra.py（知识文档 / 设备指标 / 历史工单）…'
& $Python (Join-Path $Root 'scripts\seed_extra.py')
if ($LASTEXITCODE -ne 0) { throw 'seed_extra.py 执行失败' }

Write-Host ''
Write-Host '数据库初始化完成（含 17 条预警规则、满意度字段、biz_sequence 序列表）。若后端与 AI 服务已在运行，请调用一次重建索引：'
Write-Host '  登录后台 -> 知识库管理 -> 重建向量索引（或 POST /api/knowledge/reindex）'

