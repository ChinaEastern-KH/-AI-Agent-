# ============================================================
# 15 激活 r3 权重（归档当前 r2 线上权重）→ 重启双后端 → 20 题复评（llama + OpenVINO）
# 前置：已运行 14_train_refusal_r3.ps1 生成 r3 产物；后端 8080 / AI 8000 已启动
# 用法：powershell -ExecutionPolicy Bypass -File scripts\15_activate_r3_reeval.ps1
#       可选：-SkipEval 只激活不评测；-ThreadsOv 8（默认 8，与首轮同口径）
# 说明：当前线上 r2 权重（aiops-qwen3b-q4_k_m.gguf、aiops-qwen3b-ov-int4）会移动到
#       models\archive_r2_<时间戳>\ 归档，可随时拷回回退；r3 权重复制为线上文件名。
# ============================================================
param(
    [switch]$SkipEval,
    [int]$ThreadsLlama = 8,
    [int]$ThreadsOv = 8
)
$ErrorActionPreference = 'Stop'
$FtDir = Split-Path -Parent $PSScriptRoot
$AiDir = Split-Path -Parent $FtDir
$Repo = Split-Path -Parent $AiDir
$LogDir = Join-Path $Repo '.runtime\logs'
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

$models = Join-Path $FtDir 'models'
$q4Production = Join-Path $models 'aiops-qwen3b-q4_k_m.gguf'
$ovProduction = Join-Path $models 'aiops-qwen3b-ov-int4'
$q4R3 = Join-Path $models 'aiops-qwen3b-q4_k_m-r3.gguf'
$ovR3 = Join-Path $models 'aiops-qwen3b-ov-int4-r3'
if (-not (Test-Path $q4R3)) { Write-Host "[ERROR] 缺少 $q4R3（先运行 14_train_refusal_r3.ps1）" -ForegroundColor Red; exit 1 }
if (-not (Test-Path (Join-Path $ovR3 'openvino_model.bin'))) { Write-Host "[ERROR] 缺少 $ovR3（先运行 14_train_refusal_r3.ps1）" -ForegroundColor Red; exit 1 }

$stamp = Get-Date -Format 'yyyyMMdd_HHmm'
$archive = Join-Path $models ("archive_r2_" + $stamp)
New-Item -ItemType Directory -Force -Path $archive | Out-Null

function Stop-Port([int]$Port) {
    $c = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    if ($c) {
        $pids = @($c | Select-Object -ExpandProperty OwningProcess -Unique)
        foreach ($procId in $pids) { Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue }
        Start-Sleep -Seconds 2
        Write-Host "已停止端口 $Port 的服务（pid=$($pids -join ',')）" -ForegroundColor DarkGray
    }
}

Write-Host '=== [1/5] 停止双后端 → 归档 r2 线上权重 → 激活 r3 ===' -ForegroundColor Cyan
# 必须先停服务再移动权重文件：Windows 下 llama-server / OV 进程正在读取的文件无法重命名
Stop-Port 11434
Stop-Port 11435
if (Test-Path $q4Production) {
    Move-Item $q4Production (Join-Path $archive 'aiops-qwen3b-q4_k_m.gguf') -Force
} else {
    Write-Host '[WARN] 未找到 r2 线上 GGUF，跳过其归档' -ForegroundColor Yellow
}
if (Test-Path $ovProduction) {
    Move-Item $ovProduction (Join-Path $archive 'aiops-qwen3b-ov-int4') -Force
} else {
    Write-Host '[WARN] 未找到 r2 线上 OpenVINO 目录，跳过其归档' -ForegroundColor Yellow
}
Copy-Item $q4R3 $q4Production -Force
Copy-Item $ovR3 $ovProduction -Recurse -Force
[pscustomobject]@{
    archivedAt = (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')
    archiveDir = $archive
    note = 'r2 (2026-12-30 续训) 线上权重归档；回退时把本目录内 aiops-qwen3b-q4_k_m.gguf 与 aiops-qwen3b-ov-int4 移回 models\ 后重启 11434/11435 即可'
} | ConvertTo-Json | Set-Content -Path (Join-Path $archive 'manifest.json') -Encoding UTF8
Write-Host "[OK] r2 权重已归档到 $archive；r3 已复制为线上文件名" -ForegroundColor Green

Write-Host '=== [2/5] 启动 llama.cpp（:11434，r3 GGUF） ===' -ForegroundColor Cyan
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot '05_start_llama_server.ps1') -Threads $ThreadsLlama
if ($LASTEXITCODE -ne 0) { Write-Host '[ERROR] llama-server 启动失败' -ForegroundColor Red; exit 1 }

Write-Host '=== [3/5] 启动 OpenVINO（:11435，r3 int4） ===' -ForegroundColor Cyan
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot '09_start_ov_server.ps1') -Threads $ThreadsOv
if ($LASTEXITCODE -ne 0) { Write-Host '[WARN] OpenVINO 服务启动失败：仅影响 ov3b 复评，不影响 llama 主链路' -ForegroundColor Yellow }

Write-Host '=== [4/5] 确保 AI 服务指向 llama.cpp 本地模型 ===' -ForegroundColor Cyan
try {
    $h = (Invoke-WebRequest 'http://127.0.0.1:8000/health' -TimeoutSec 5 -UseBasicParsing).Content
    if ($h -notmatch 'aiops-qwen3b-local@http://127.0.0.1:11434') {
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot '11_switch_env_llama.ps1')
    } else {
        Write-Host '[OK] AI 服务已在本地 llama.cpp 后端' -ForegroundColor Green
    }
} catch {
    Write-Host '[ERROR] AI 服务（8000）未就绪，请先启动后重跑本脚本' -ForegroundColor Red; exit 1
}

if ($SkipEval) {
    Write-Host '[SKIP] -SkipEval：未执行 20 题复评' -ForegroundColor Yellow
    exit 0
}

Write-Host '=== [5/5] 双后端 20 题复评（tuned3b → 切 OV → ov3b → 切回 llama → score/report） ===' -ForegroundColor Cyan
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot '13_reeval_both_backends.ps1')
if ($LASTEXITCODE -ne 0) { Write-Host '[ERROR] 双后端复评失败，查看 .runtime\logs\reeval_*.log' -ForegroundColor Red; exit 1 }
Write-Host ''
Write-Host '[OK] r3 已激活并完成双后端复评。结果：.runtime\eval_scores.json、.runtime\logs\reeval_*_*.log' -ForegroundColor Green
Write-Host '回退 r2：把归档目录里的 aiops-qwen3b-q4_k_m.gguf 与 aiops-qwen3b-ov-int4 移回 models\，再依次运行 05/09 并重启 AI。'
