# ============================================================
# 07 恢复 06 之前的 ai-service\.env（如 DeepSeek 配置），并重启 AI 服务
# 用法：powershell -ExecutionPolicy Bypass -File scripts\07_switch_env_back.ps1
#       -NoRestart 仅恢复 .env 不重启 AI
# ============================================================
param([switch]$NoRestart)
$ErrorActionPreference = 'Stop'
$FtDir = Split-Path -Parent $PSScriptRoot
$AiDir = Split-Path -Parent $FtDir
$Repo = Split-Path -Parent $AiDir
$envFile = Join-Path $AiDir '.env'
$backup = Join-Path $AiDir '.env.bak_before_local'
if (-not (Test-Path $backup)) { Write-Host "[ERROR] 未找到备份 $backup（尚未执行过 06_switch_env_local.ps1？）" -ForegroundColor Red; exit 1 }
Copy-Item $backup $envFile -Force
Remove-Item $backup -Force
Write-Host "已从备份恢复 ai-service\.env：" -ForegroundColor Green
Select-String -Path $envFile -Pattern '^LLM_' | ForEach-Object {
    if ($_.Line -match '^LLM_API_KEY=') { 'LLM_API_KEY=***（已恢复）' } else { $_.Line }
}
if ($NoRestart) { exit 0 }
$c = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
if ($c) { Stop-Process -Id $c[0].OwningProcess -Force -ErrorAction SilentlyContinue; Start-Sleep -Seconds 2; Write-Host '已停止旧 AI 服务（8000）' }
$logDir = Join-Path $Repo '.runtime\logs'; New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$env:HF_ENDPOINT = 'https://hf-mirror.com'; $env:HF_HUB_OFFLINE = '1'
$py = Join-Path $Repo '.runtime\venv\Scripts\python.exe'
$p = Start-Process -FilePath $py -ArgumentList '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8000' `
    -WorkingDirectory $AiDir -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $logDir 'ai.out.log') -RedirectStandardError (Join-Path $logDir 'ai.err.log') -PassThru
Write-Host "AI 服务启动中 pid=$($p.Id)，等待 /health…"
for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep -Seconds 2
    try {
        $r = (Invoke-WebRequest 'http://127.0.0.1:8000/health' -TimeoutSec 4).Content
        if ($r -match '"status":"ok"') { Write-Host $r; Write-Host '[OK] AI 服务已恢复原 LLM 配置' -ForegroundColor Green; exit 0 }
    } catch {}
}
Write-Host '[ERROR] AI 服务 60 秒内未就绪，查看 .runtime\logs\ai.err.log' -ForegroundColor Red; exit 1