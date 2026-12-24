# ============================================================
# 独立命令行数据库备份脚本（配合 Windows 任务计划程序可实现系统级定期备份）
# 说明：系统内另有 Spring 定时备份（默认每天 02:30，POST /api/system/backup 可手动触发），两种方式任选。
# 用法：执行 scripts\backup-db.ps1 [-Keep 14] [-BackupDir <目录>]
# ============================================================
param(
    [int]$Keep = 14,
    [string]$BackupDir = "",
    [int]$Port = 3307,
    [string]$DbUser = "root",
    [string]$Password = ""
)
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
if (-not $BackupDir) { $BackupDir = Join-Path $Root '.runtime\backups' }
New-Item -ItemType Directory -Force -Path $BackupDir | Out-Null

$MysqlHome = $null
$Tools = Join-Path $Root '.runtime\tools'
$dirs = @()
if (Test-Path $Tools) { $dirs = Get-ChildItem $Tools -Directory -Filter 'mysql-*' | Sort-Object Name -Descending | ForEach-Object { $_.FullName } }
$dirs += 'C:\Program Files\MySQL\MySQL Server 8.0'
foreach ($d in $dirs) { if ($d -and (Test-Path (Join-Path $d 'bin\mysqldump.exe'))) { $MysqlHome = $d; break } }
if (-not $MysqlHome) {
    $cmd = (Get-Command mysqldump.exe -ErrorAction SilentlyContinue).Source
    if ($cmd) { $MysqlHome = Split-Path (Split-Path $cmd -Parent) -Parent }
}
if (-not $MysqlHome) { throw '未找到 mysqldump.exe，请检查便携 MySQL 或系统 PATH' }

$ts = Get-Date -Format 'yyyyMMdd_HHmmss'
$outFile = Join-Path $BackupDir "ai_ops_$ts.sql"
$tmpCnf = Join-Path $env:TEMP "aiops_my_$PID.cnf"
$tmpOut = Join-Path $env:TEMP "aiops_dump_$PID.sql"
$lines = @('[client]', 'host=127.0.0.1', "port=$Port", "user=$DbUser", "password=$Password")
[System.IO.File]::WriteAllText($tmpCnf, ($lines -join "`r`n") + "`r`n", [System.Text.Encoding]::UTF8)
try {
    & (Join-Path $MysqlHome 'bin\mysqldump.exe') "--defaults-extra-file=$tmpCnf" --single-transaction --skip-lock-tables --default-character-set=utf8mb4 "--result-file=$tmpOut" ai_ops
    if ($LASTEXITCODE -ne 0) { throw "mysqldump 执行失败，退出码 $LASTEXITCODE" }
    Copy-Item $tmpOut $outFile
    Remove-Item $tmpOut -ErrorAction SilentlyContinue
    Get-ChildItem $BackupDir -Filter 'ai_ops_*.sql' | Sort-Object LastWriteTime -Descending | Select-Object -Skip $Keep | ForEach-Object { Remove-Item $_.FullName -ErrorAction SilentlyContinue }
    $sizeKB = [math]::Round((Get-Item $outFile).Length / 1KB, 1)
    Write-Host "备份成功: $outFile ($sizeKB KB)"
} finally {
    Remove-Item $tmpCnf -ErrorAction SilentlyContinue
}

