# ============================================================
# 初始化数据库（可重复执行，会清空并重建 ai_ops 库表与全部演示数据）
# 步骤：建库 -> schema.sql -> seed_base.sql -> seed_extra.py(知识文档/指标/历史工单)
# 用法： powershell -ExecutionPolicy Bypass -File scripts\init-db.ps1
# ============================================================
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$MysqlBin = 'C:\Program Files\MySQL\MySQL Server 8.0\bin'
$mysql = Join-Path $MysqlBin 'mysql.exe'
$Python = 'D:\program files\python\python.exe'
if (-not (Test-Path $Python)) { $Python = (Get-Command python -ErrorAction SilentlyContinue).Source }

function Test-Port([int]$Port) {
    return [bool](Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
}

if (-not (Test-Port 3307)) {
    Write-Host 'MySQL(3307) 未运行，先执行 start-all.ps1 或手动启动项目 MySQL 实例'
    $mysqld = Join-Path $MysqlBin 'mysqld.exe'
    $dataDir = Join-Path $Root '.runtime\mysql\data'
    if (-not (Test-Path $dataDir)) {
        New-Item -ItemType Directory -Force -Path $dataDir | Out-Null
        & $mysqld --no-defaults '--initialize-insecure' "--datadir=$dataDir" | Out-Null
    }
    $args = "--no-defaults `"--basedir=C:\Program Files\MySQL\MySQL Server 8.0`" `"--datadir=$dataDir`" --port=3307 --bind-address=127.0.0.1 --character-set-server=utf8mb4"
    Start-Process -FilePath $mysqld -ArgumentList $args -WindowStyle Hidden | Out-Null
    for ($i = 0; $i -lt 30; $i++) { if (Test-Port 3307) { break }; Start-Sleep -Seconds 1 }
}

$common = @('--no-defaults', '--host=127.0.0.1', '--port=3307', '--user=root', '--default-character-set=utf8mb4')

Write-Host '[1/4] 创建数据库 ai_ops…'
'CREATE DATABASE IF NOT EXISTS ai_ops DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci;' | & $mysql @common

Write-Host '[2/4] 执行 sql\schema.sql…'
# 注意：用 mysql 客户端自带的 source 命令读文件，避免 PowerShell 管道转码导致中文乱码
$schemaPath = (Join-Path $Root 'sql\schema.sql').Replace('\', '/')
& $mysql @common ai_ops "--execute=source $schemaPath"
if ($LASTEXITCODE -ne 0) { throw 'schema.sql 执行失败' }

Write-Host '[3/4] 执行 sql\seed_base.sql…'
$seedPath = (Join-Path $Root 'sql\seed_base.sql').Replace('\', '/')
& $mysql @common ai_ops "--execute=source $seedPath"
if ($LASTEXITCODE -ne 0) { throw 'seed_base.sql 执行失败' }

Write-Host '[4/4] 执行 scripts\seed_extra.py（知识文档 / 设备指标 / 历史工单）…'
& $Python (Join-Path $Root 'scripts\seed_extra.py')

Write-Host ''
Write-Host '数据库初始化完成。若后端与 AI 服务已在运行，请调用一次重建索引：'
Write-Host '  登录后台 -> 知识库管理 -> 重建向量索引（或 POST /api/knowledge/reindex）'