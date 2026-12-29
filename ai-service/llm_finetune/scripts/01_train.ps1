# ============================================================
# 01 训练 QLoRA（RTX 4070 Laptop 8GB）
# 用法：powershell -ExecutionPolicy Bypass -File scripts\01_train.ps1
# 日志：saves\train_4070.log；输出：saves\qwen3b-aiops-qlora\
# ============================================================
$ErrorActionPreference = 'Stop'
$FtDir = Split-Path -Parent $PSScriptRoot
Set-Location $FtDir
New-Item -ItemType Directory -Force -Path (Join-Path $FtDir 'saves') | Out-Null
$log = Join-Path $FtDir 'saves\train_4070.log'

if (-not (Get-Command llamafactory-cli -ErrorAction SilentlyContinue)) {
    Write-Host '[ERROR] 未找到 llamafactory-cli。请先执行：' -ForegroundColor Red
    Write-Host '  pip install llamafactory   （或 git clone https://github.com/hiyouga/LLaMA-Factory && cd LLaMA-Factory && pip install -e .）'
    exit 1
}
Write-Host "开始训练：configs\qwen3b_qlora_4070.yaml（日志 → $log）" -ForegroundColor Cyan
& llamafactory-cli train configs\qwen3b_qlora_4070.yaml 2>&1 | Tee-Object -FilePath $log
if ($LASTEXITCODE -ne 0) {
    Write-Host "[ERROR] 训练失败（exit=$LASTEXITCODE）。常见处理：" -ForegroundColor Red
    Write-Host '  1) CUDA OOM：把 configs\qwen3b_qlora_4070.yaml 的 cutoff_len 改为 768、gradient_accumulation_steps 改为 16、lora_rank 改为 8'
    Write-Host '  2) bitsandbytes 4bit 在 Windows 加载失败：改用 WSL2/Ubuntu 运行，或换 Qwen2.5-1.5B-Instruct 并去掉 quantization_bit 两行'
    exit 1
}
Write-Host "训练完成，适配器目录：$FtDir\saves\qwen3b-aiops-qlora" -ForegroundColor Green
Get-ChildItem (Join-Path $FtDir 'saves\qwen3b-aiops-qlora') -ErrorAction SilentlyContinue | Select-Object Name, Length | Format-Table -AutoSize