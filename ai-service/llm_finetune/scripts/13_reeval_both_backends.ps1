# ============================================================
# 13 续训权重双后端 20 题复评（tuned3b = llama.cpp Q4_K_M；ov3b = OpenVINO int4）
# 用法：powershell -ExecutionPolicy Bypass -File scripts\13_reeval_both_backends.ps1
# 前置：后端 8080 / AI 8000 已启动；llama-server 11434 已加载续训 Q4_K_M。
# 流程：llama 复评 -> 确保 OV server(11435) -> 切 OV -> ov3b 复评 -> 切回 llama -> score/report
# 日志：.runtime\logs\reeval_<label>_*.log；结果：.runtime\eval_gen_tuned3b.json / eval_gen_ov3b.json / eval_scores.json
# ============================================================
$ErrorActionPreference = 'Stop'
$FtDir = Split-Path -Parent $PSScriptRoot
$AiDir = Split-Path -Parent $FtDir
$Repo = Split-Path -Parent $AiDir
$py = Join-Path $Repo '.runtime\venv\Scripts\python.exe'
$logDir = Join-Path $Repo '.runtime\logs'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$stamp = Get-Date -Format 'yyyyMMdd_HHmm'

function Run-Switch([string]$script, [string]$expect) {
    # 不用 -Wait：Start-Process -Wait 会因孙进程(uvicorn)持有 stdout 管道而永久挂起；
    # 改为 detached 启动 + 轮询 /health 的 llm 字段确认切换生效。
    Start-Process -FilePath powershell -ArgumentList '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $PSScriptRoot $script) `
        -RedirectStandardOutput (Join-Path $logDir ("reeval_switch_" + $script + ".log")) `
        -RedirectStandardError (Join-Path $logDir ("reeval_switch_" + $script + ".err.log")) | Out-Null
    $ok = $false
    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Seconds 2
        try {
            $r = (Invoke-WebRequest 'http://127.0.0.1:8000/health' -TimeoutSec 4 -UseBasicParsing).Content
            if ($r -match [regex]::Escape($expect)) { $ok = $true; break }
        } catch {}
    }
    if (-not $ok) { throw "switch $script 未生效（health 未出现 $expect）" }
}

Write-Host '[1/6] llama.cpp 后端复评 tuned3b（20 题，CPU 约 10~15 分钟）'
& $py -X utf8 (Join-Path $Repo 'scripts\eval_retrieval.py') gen --label tuned3b *> (Join-Path $logDir "reeval_tuned3b_$stamp.log")
if ($LASTEXITCODE -ne 0) { throw 'eval tuned3b failed' }

Write-Host '[2/6] 确保 OpenVINO server（11435）在运行'
$ov = Get-NetTCPConnection -LocalPort 11435 -State Listen -ErrorAction SilentlyContinue
if (-not $ov) {
    $p = Start-Process -FilePath powershell -ArgumentList '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $PSScriptRoot '09_start_ov_server.ps1') `
        -RedirectStandardOutput (Join-Path $logDir 'reeval_ov_start.log') -RedirectStandardError (Join-Path $logDir 'reeval_ov_start.err.log') -Wait -PassThru
    if ($p.ExitCode -ne 0) { throw '09_start_ov_server failed' }
}

Write-Host '[3/6] 切 .env 到 OpenVINO 并重启 AI'
Run-Switch '10_switch_env_openvino.ps1' 'aiops-qwen3b-ov-int4@http://127.0.0.1:11435'

Write-Host '[4/6] OpenVINO 后端复评 ov3b（20 题，约 15 分钟）'
& $py -X utf8 (Join-Path $Repo 'scripts\eval_retrieval.py') gen --label ov3b *> (Join-Path $logDir "reeval_ov3b_$stamp.log")
if ($LASTEXITCODE -ne 0) { throw 'eval ov3b failed' }

Write-Host '[5/6] 切回 llama.cpp 并重启 AI'
Run-Switch '11_switch_env_llama.ps1' 'aiops-qwen3b-local@http://127.0.0.1:11434'

Write-Host '[6/6] 汇总打分与报告'
& $py -X utf8 (Join-Path $Repo 'scripts\eval_retrieval.py') score *> (Join-Path $logDir "reeval_score_$stamp.log")
& $py -X utf8 (Join-Path $Repo 'scripts\eval_retrieval.py') report *> (Join-Path $logDir "reeval_report_$stamp.log")
Write-Host '[OK] 复评完成：eval_gen_tuned3b.json / eval_gen_ov3b.json / eval_scores.json 已更新'