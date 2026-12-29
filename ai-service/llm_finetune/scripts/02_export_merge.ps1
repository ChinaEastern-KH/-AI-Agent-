# ============================================================
# 02 合并 LoRA 适配器为完整 HF 模型
# 用法：powershell -ExecutionPolicy Bypass -File scripts\02_export_merge.ps1
# 输入：saves\qwen3b-aiops-qlora\ ；输出：models\aiops-qwen3b-merged\
# ============================================================
$ErrorActionPreference = 'Stop'
$FtDir = Split-Path -Parent $PSScriptRoot
Set-Location $FtDir
$adapterDir = Join-Path $FtDir 'saves\qwen3b-aiops-qlora'
if (-not (Test-Path (Join-Path $adapterDir 'adapter_config.json'))) {
    Write-Host "[ERROR] 未找到训练输出适配器：$adapterDir（请先运行 01_train.ps1）" -ForegroundColor Red
    exit 1
}
if (-not (Get-Command llamafactory-cli -ErrorAction SilentlyContinue)) {
    Write-Host '[ERROR] 未找到 llamafactory-cli' -ForegroundColor Red; exit 1
}
Write-Host '开始合并导出（export_device=cpu，约 1~2 分钟）…' -ForegroundColor Cyan
& llamafactory-cli export configs\qwen3b_export.yaml 2>&1 | Tee-Object -FilePath (Join-Path $FtDir 'saves\export_merge.log')
if ($LASTEXITCODE -ne 0) { Write-Host "[ERROR] 合并导出失败（exit=$LASTEXITCODE）" -ForegroundColor Red; exit 1 }
$outDir = Join-Path $FtDir 'models\aiops-qwen3b-merged'
Write-Host "合并完成：$outDir" -ForegroundColor Green
Get-ChildItem $outDir -ErrorAction SilentlyContinue | Select-Object Name, @{n = 'MB'; e = { [math]::Round($_.Length / 1MB, 1) } } | Format-Table -AutoSize