# ============================================================
# 11 把 ai-service\.env 切回 llama.cpp 本地微调模型（:11434，GGUF），并重启 AI 服务
# 用法：powershell -ExecutionPolicy Bypass -File scripts\11_switch_env_llama.ps1
# 说明：全本地化配置（LLM_LOCAL_ONLY=true），只把 LLM_* 改回 llama-server（:11434 本地微调模型）。
# ============================================================
param(
    [string]$ModelName = 'aiops-qwen3b-local',
    [int]$Port = 11434,
    [switch]$NoRestart
)
$ErrorActionPreference = 'Stop'
$FtDir = Split-Path -Parent $PSScriptRoot
$AiDir = Split-Path -Parent $FtDir
$Repo = Split-Path -Parent $AiDir
$envFile = Join-Path $AiDir '.env'
if (-not (Test-Path $envFile)) { Write-Host "[ERROR] 未找到 $envFile" -ForegroundColor Red; exit 1 }
$text = [IO.File]::ReadAllText($envFile, [Text.Encoding]::UTF8)
function Set-EnvLine([string]$text, [string]$key, [string]$val) {
    if ($text -match ("(?m)^" + [regex]::Escape($key) + "=.*$")) {
        return [regex]::Replace($text, ("(?m)^" + [regex]::Escape($key) + "=.*$"), ($key + "=" + $val))
    } else {
        return $text.TrimEnd() + "`n" + $key + "=" + $val + "`n"
    }
}
$text = Set-EnvLine $text 'LLM_API_KEY' 'sk-local-llama'
$text = Set-EnvLine $text 'LLM_BASE_URL' ("http://127.0.0.1:" + $Port + "/v1")
$text = Set-EnvLine $text 'LLM_MODEL' $ModelName
$text = Set-EnvLine $text 'LLM_TIMEOUT' '300'
[IO.File]::WriteAllText($envFile, $text, (New-Object Text.UTF8Encoding($false)))
Write-Host "已切回 llama.cpp ai-service\.env：" -ForegroundColor Green
Select-String -Path $envFile -Pattern '^LLM_' | ForEach-Object { $_.Line }
if ($NoRestart) { Write-Host '-NoRestart：请手动重启 AI 服务（8000）使配置生效。'; exit 0 }

$llama = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if (-not $llama) { Write-Host "[WARN] 端口 $Port 未监听：请先运行 scripts\05_start_llama_server.ps1。" -ForegroundColor Yellow }

$c = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
if ($c) { Stop-Process -Id $c[0].OwningProcess -Force -ErrorAction SilentlyContinue; Start-Sleep -Seconds 2; Write-Host '已停止旧 AI 服务（8000）' }
$logDir = Join-Path $Repo '.runtime\logs'; New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$env:HF_ENDPOINT = 'https://hf-mirror.com'; $env:HF_HUB_OFFLINE = '1'
$py = Join-Path $Repo '.runtime\venv\Scripts\python.exe'
$p = Start-Process -FilePath $py -ArgumentList '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8000' `
    -WorkingDirectory $AiDir -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $logDir 'ai.out.log') -RedirectStandardError (Join-Path $logDir 'ai.err.log') -PassThru
Write-Host "AI 服务启动中 pid=$($p.Id)，等待 /health…"
$ok = $false
for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep -Seconds 2
    try {
        $r = (Invoke-WebRequest 'http://127.0.0.1:8000/health' -TimeoutSec 4 -UseBasicParsing).Content
        if ($r -match '"status":"ok"') { $ok = $true; Write-Host $r; break }
    } catch {}
}
if ($ok) { Write-Host "[OK] AI 服务已切回 llama.cpp（llm 字段应为 $ModelName@http://127.0.0.1:$Port/v1）" -ForegroundColor Green }
else {
    Write-Host '[ERROR] AI 服务 60 秒内未就绪，请查看 .runtime\logs\ai.err.log' -ForegroundColor Red
    Get-Content (Join-Path $logDir 'ai.err.log') -Tail 20 -ErrorAction SilentlyContinue
    exit 1
}