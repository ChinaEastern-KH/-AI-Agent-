# ============================================================
# 05 启动 llama-server（本地部署微调后 GGUF 模型，OpenAI 兼容 :11434）
# 用法：
#   powershell -ExecutionPolicy Bypass -File scripts\05_start_llama_server.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\05_start_llama_server.ps1 -NgL 99      # 4070 机器用 CUDA 版 llama-server 可 GPU 卸载
#   powershell -ExecutionPolicy Bypass -File scripts\05_start_llama_server.ps1 -ModelPath <gguf> -Threads 8
# 日志：.runtime\logs\llama-server.out.log / llama-server.err.log
# ============================================================
param(
    [string]$ModelPath = '',
    [int]$Port = 11434,
    [int]$Threads = 8,
    [int]$NgL = 0,
    [int]$Ctx = 4096
)
$ErrorActionPreference = 'Stop'
$FtDir = Split-Path -Parent $PSScriptRoot
$Repo = Split-Path -Parent (Split-Path -Parent $FtDir)
if (-not $ModelPath) { $ModelPath = Join-Path $FtDir 'models\aiops-qwen3b-q4_k_m.gguf' }
if (-not (Test-Path $ModelPath)) {
    Write-Host "[ERROR] 未找到模型文件：$ModelPath（请先完成 02/03/04 或把 GGUF 拷到该路径）" -ForegroundColor Red
    exit 1
}
$busy = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($busy) {
    Write-Host "端口 $Port 已有进程监听（pid=$($busy[0].OwningProcess)），视为 llama-server 已启动。" -ForegroundColor Yellow
    exit 0
}
$cands = @()
if ($env:LLAMA_SERVER_EXE) { $cands += $env:LLAMA_SERVER_EXE }
$cands += (Join-Path $Repo '.runtime\llm\llama-cpu\llama-server.exe')
$cands += (Join-Path $Repo '.runtime\llm\llama.cpp\build\bin\Release\llama-server.exe')
$cands += (Join-Path $FtDir 'llama.cpp\build\bin\Release\llama-server.exe')
$cmd = Get-Command llama-server.exe -ErrorAction SilentlyContinue
if ($cmd) { $cands += $cmd.Source }
$exe = $cands | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if (-not $exe) {
    Write-Host '[ERROR] 未找到 llama-server.exe。请下载 llama.cpp Windows 发行版（CPU 或 CUDA 版）解压到 .runtime\llm\llama-cpu\' -ForegroundColor Red
    exit 1
}
$logDir = Join-Path $Repo '.runtime\logs'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$outLog = Join-Path $logDir 'llama-server.out.log'
$errLog = Join-Path $logDir 'llama-server.err.log'
$argList = @('-m', "`"$ModelPath`"", '--host', '127.0.0.1', '--port', "$Port", '-t', "$Threads", '-c', "$Ctx")
if ($NgL -gt 0) { $argList += @('-ngl', "$NgL") }
Write-Host "启动 llama-server：$exe`n  model=$ModelPath port=$Port threads=$Threads ctx=$Ctx ngl=$NgL" -ForegroundColor Cyan
$p = Start-Process -FilePath $exe -ArgumentList $argList -WindowStyle Hidden -RedirectStandardOutput $outLog -RedirectStandardError $errLog -PassThru
Write-Host "pid=$($p.Id)，等待就绪（最多 120 秒）…"
$ok = $false
for ($i = 0; $i -lt 120; $i++) {
    Start-Sleep -Seconds 1
    if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) { $ok = $true; break }
    if ($p.HasExited) { break }
}
if ($ok) {
    try {
        $h = Invoke-WebRequest "http://127.0.0.1:$Port/health" -TimeoutSec 5 -UseBasicParsing
        Write-Host "[OK] llama-server 已就绪：http://127.0.0.1:$Port/v1  ($($h.Content))" -ForegroundColor Green
    } catch {
        Write-Host "[OK] 端口 $Port 已监听（/health 暂未返回，可看日志）" -ForegroundColor Yellow
    }
    Write-Host '下一步：运行 scripts\06_switch_env_local.ps1 把 AI 服务切到本地模型并重启 AI。'
} else {
    Write-Host "[ERROR] llama-server 未在 120 秒内就绪，查看日志：$errLog" -ForegroundColor Red
    if (Test-Path $errLog) { Get-Content $errLog -Tail 20 }
    exit 1
}