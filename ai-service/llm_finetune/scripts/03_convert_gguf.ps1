# ============================================================
# 03 将合并后的 HF 模型转换为 GGUF（F16）
# 前置：准备 llama.cpp（git clone https://github.com/ggml-org/llama.cpp 或下载源码 zip）
# 用法：
#   powershell -ExecutionPolicy Bypass -File scripts\03_convert_gguf.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\03_convert_gguf.ps1 -LlamaCppDir D:\llama.cpp -PythonExe "C:\conda\envs\llm\python.exe"
# 输出：models\aiops-qwen3b-f16.gguf
# 说明：转换脚本需要 transformers / torch / sentencepiece / protobuf；建议直接用训练环境的 Python。
# ============================================================
param(
    [string]$LlamaCppDir = $env:LLAMA_CPP_DIR,
    [string]$PythonExe = 'python'
)
$ErrorActionPreference = 'Stop'
$FtDir = Split-Path -Parent $PSScriptRoot
$Repo = Split-Path -Parent (Split-Path -Parent $FtDir)
if (-not $LlamaCppDir) { $LlamaCppDir = Join-Path $Repo '.runtime\llm\llama.cpp' }
$convert = Join-Path $LlamaCppDir 'convert_hf_to_gguf.py'
if (-not (Test-Path $convert)) {
    Write-Host "[ERROR] 未找到 $convert" -ForegroundColor Red
    Write-Host '请先获取 llama.cpp 源码：git clone https://github.com/ggml-org/llama.cpp .runtime\llm\llama.cpp'
    exit 1
}
$merged = Join-Path $FtDir 'models\aiops-qwen3b-merged'
$outFile = Join-Path $FtDir 'models\aiops-qwen3b-f16.gguf'
if (-not (Test-Path (Join-Path $merged 'config.json'))) {
    Write-Host "[ERROR] 未找到合并模型：$merged（请先运行 02_export_merge.ps1）" -ForegroundColor Red; exit 1
}
Write-Host "转换：$merged → $outFile" -ForegroundColor Cyan
& $PythonExe $convert $merged --outfile $outFile --outtype f16 2>&1 | Tee-Object -FilePath (Join-Path $FtDir 'saves\convert_gguf.log')
if ($LASTEXITCODE -ne 0) { Write-Host "[ERROR] GGUF 转换失败（exit=$LASTEXITCODE）" -ForegroundColor Red; exit 1 }
Write-Host "转换完成：$outFile（$([math]::Round((Get-Item $outFile).Length / 1MB, 1)) MB）" -ForegroundColor Green