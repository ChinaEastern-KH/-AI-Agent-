# ============================================================
# 09 启动 OpenVINO GenAI 本地推理服务（OpenAI 兼容 :11435）
# 前置：.runtime\ov-venv 已安装 openvino / openvino-genai；已导出 models\aiops-qwen3b-ov-int4
# 用法：powershell -ExecutionPolicy Bypass -File scripts\09_start_ov_server.ps1
#       -Device CPU -Threads 8 -Port 11435
# 日志：.runtime\logs\ov-server.out.log / ov-server.err.log
# ============================================================
param(
    [string]$ModelPath = '',
    [string]$Port = 11435,
    [int]$Threads = 8,
    [string]$Device = 'CPU'
)
$ErrorActionPreference = 'Stop'
$FtDir = Split-Path -Parent $PSScriptRoot
$Repo = Split-Path -Parent (Split-Path -Parent $FtDir)
if (-not $ModelPath) { $ModelPath = Join-Path $FtDir 'models\aiops-qwen3b-ov-int4' }
if (-not (Test-Path $ModelPath)) {
    Write-Host "[ERROR] 未找到 OpenVINO 模型目录：$ModelPath（先运行 optimum-cli export openvino ...）" -ForegroundColor Red
    exit 1
}
$busy = Get-NetTCPConnection -LocalPort ([int]$Port) -State Listen -ErrorAction SilentlyContinue
if ($busy) {
    Write-Host "端口 $Port 已有进程监听（pid=$($busy[0].OwningProcess)），视为 OpenVINO 服务已启动。" -ForegroundColor Yellow
    exit 0
}
$py = Join-Path $Repo '.runtime\ov-venv\Scripts\python.exe'
$serverScript = Join-Path $PSScriptRoot 'ov_openai_server.py'
if (-not (Test-Path $py)) { Write-Host "[ERROR] 未找到 OpenVINO venv：$py" -ForegroundColor Red; exit 1 }
$logDir = Join-Path $Repo '.runtime\logs'; New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$outLog = Join-Path $logDir 'ov-server.out.log'
$errLog = Join-Path $logDir 'ov-server.err.log'
$env:PYTHONUTF8 = '1'; $env:PYTHONIOENCODING = 'utf-8'; $env:HF_HUB_OFFLINE = '1'
$argsList = @('-u', $serverScript, '--model', $ModelPath, '--port', "$Port", '--device', $Device, '--threads', "$Threads")
Write-Host "启动 OpenVINO 服务：$py`n  script=$serverScript`n  model=$ModelPath device=$Device threads=$Threads port=$Port" -ForegroundColor Cyan
$p = Start-Process -FilePath $py -ArgumentList $argsList -WorkingDirectory $Repo -WindowStyle Hidden `
    -RedirectStandardOutput $outLog -RedirectStandardError $errLog -PassThru
Write-Host "pid=$($p.Id)，等待就绪（最多 60 秒）…"
$ok = $false
for ($i = 0; $i -lt 60; $i++) {
    Start-Sleep -Seconds 1
    try {
        $r = Invoke-WebRequest "http://127.0.0.1:$Port/health" -TimeoutSec 2 -UseBasicParsing
        if ($r.StatusCode -eq 200) { $ok = $true; Write-Host "[OK] $($r.Content)" -ForegroundColor Green; break }
    } catch {}
    if ($p.HasExited) { break }
}
if (-not $ok) {
    Write-Host "[ERROR] OpenVINO 服务未在 60 秒内就绪，查看日志：$errLog" -ForegroundColor Red
    if (Test-Path $errLog) { Get-Content $errLog -Tail 30 }
    if (Test-Path $outLog) { Get-Content $outLog -Tail 30 }
    exit 1
}
Write-Host "下一步：运行 scripts\10_switch_env_openvino.ps1 把 AI 服务切到 OpenVINO 并重启 AI。"