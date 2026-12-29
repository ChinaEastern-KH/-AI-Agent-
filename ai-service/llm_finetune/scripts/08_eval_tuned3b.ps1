# ============================================================
# 08 微调模型 20 题评测（与 deepseek / extractive / llama3b 同口径对比）
# 前置：
#   1) 已运行 05_start_llama_server.ps1（llama-server :11434 就绪）
#   2) 已运行 06_switch_env_local.ps1（AI 服务 .env 指向本地微调模型，/health llm=aiops-qwen3b-local@...）
# 用法：powershell -ExecutionPolicy Bypass -File scripts\08_eval_tuned3b.ps1
# 产物：.runtime\eval_gen_tuned3b.json、.runtime\eval_scores.json、.runtime\logs\eval_tuned3b*.log
# 耗时：CPU 推理 20 题约 15~25 分钟（每題 50~70s），建议不要中途打断；GPU 机器会快很多。
# ============================================================
$ErrorActionPreference = 'Stop'
$FtDir = Split-Path -Parent $PSScriptRoot
$Repo = Split-Path -Parent (Split-Path -Parent $FtDir)
Set-Location $Repo
$env:PYTHONIOENCODING = 'utf-8'
$py = Join-Path $Repo '.runtime\venv\Scripts\python.exe'
$logDir = Join-Path $Repo '.runtime\logs'; New-Item -ItemType Directory -Force -Path $logDir | Out-Null

$llama = Get-NetTCPConnection -LocalPort 11434 -State Listen -ErrorAction SilentlyContinue
if (-not $llama) { Write-Host '[ERROR] llama-server（11434）未启动，请先运行 05_start_llama_server.ps1' -ForegroundColor Red; exit 1 }
try {
    $h = (Invoke-WebRequest 'http://127.0.0.1:8000/health' -TimeoutSec 5).Content
    Write-Host "AI /health: $h"
    if ($h -notmatch 'aiops-qwen3b-local') { Write-Host '[WARN] AI 服务似乎未切到本地微调模型，请先运行 06_switch_env_local.ps1' -ForegroundColor Yellow }
} catch {
    Write-Host '[ERROR] AI 服务（8000）未就绪，请先运行 06_switch_env_local.ps1（或 scripts\start-all.ps1）' -ForegroundColor Red; exit 1
}

Write-Host '=== 1/3 生成 20 题回答（--label tuned3b） ===' -ForegroundColor Cyan
& $py -X utf8 scripts\eval_retrieval.py gen --label tuned3b 2>&1 | Tee-Object -FilePath (Join-Path $logDir 'eval_tuned3b.log')
if ($LASTEXITCODE -ne 0) { Write-Host '[ERROR] gen 失败' -ForegroundColor Red; exit 1 }

Write-Host '=== 2/3 自动评分 ===' -ForegroundColor Cyan
& $py -X utf8 scripts\eval_retrieval.py score 2>&1 | Tee-Object -FilePath (Join-Path $logDir 'eval_tuned3b_score.log')
if ($LASTEXITCODE -ne 0) { Write-Host '[ERROR] score 失败' -ForegroundColor Red; exit 1 }

Write-Host '=== 3/3 汇总报告 ===' -ForegroundColor Cyan
& $py -X utf8 scripts\eval_retrieval.py report 2>&1 | Tee-Object -FilePath (Join-Path $logDir 'eval_tuned3b_report.txt')
Write-Host "`n评测完成：.runtime\eval_gen_tuned3b.json、.runtime\eval_scores.json、.runtime\logs\eval_tuned3b_report.txt" -ForegroundColor Green