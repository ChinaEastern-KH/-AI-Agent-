# ============================================================
# 04 量化 GGUF 为 Q4_K_M（约 2GB，本地 CPU 可跑）
# 前置：llama.cpp 预编译二进制（下载 llama-b*-bin-win-cpu-x64.zip 或 cuda 版，解压到
#       .runtime\llm\llama-cpu\，确保里面有 llama-quantize.exe 与 llama-server.exe）
# 用法：
#   powershell -ExecutionPolicy Bypass -File scripts\04_quantize_gguf.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\04_quantize_gguf.ps1 -LlamaBinDir "D:\llama-bxxxx-bin-win-cpu-x64"
# 输出：models\aiops-qwen3b-q4_k_m.gguf
# ============================================================
param(
    [string]$LlamaBinDir = $env:LLAMA_CPP_BIN
)
$ErrorActionPreference = 'Stop'
$FtDir = Split-Path -Parent $PSScriptRoot
$Repo = Split-Path -Parent (Split-Path -Parent $FtDir)
$inFile = Join-Path $FtDir 'models\aiops-qwen3b-f16.gguf'
$outFile = Join-Path $FtDir 'models\aiops-qwen3b-q4_k_m.gguf'
if (-not (Test-Path $inFile)) { Write-Host "[ERROR] 未找到 $inFile（请先运行 03_convert_gguf.ps1）" -ForegroundColor Red; exit 1 }

$cands = @()
if ($LlamaBinDir) { $cands += (Join-Path $LlamaBinDir 'llama-quantize.exe') }
if ($env:LLAMA_CPP_BIN) { $cands += (Join-Path $env:LLAMA_CPP_BIN 'llama-quantize.exe') }
$cands += (Join-Path $Repo '.runtime\llm\llama-cpu\llama-quantize.exe')
$cands += (Join-Path $Repo '.runtime\llm\llama.cpp\build\bin\Release\llama-quantize.exe')
$cands += (Join-Path $FtDir 'llama.cpp\build\bin\Release\llama-quantize.exe')
$cmd = Get-Command llama-quantize.exe -ErrorAction SilentlyContinue
if ($cmd) { $cands += $cmd.Source }
$exe = $cands | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if (-not $exe) {
    Write-Host '[ERROR] 未找到 llama-quantize.exe。请下载 llama.cpp Windows 发行版解压到 .runtime\llm\llama-cpu\' -ForegroundColor Red
    exit 1
}
Write-Host "使用量化器：$exe" -ForegroundColor Cyan
& $exe $inFile $outFile Q4_K_M 2>&1 | Tee-Object -FilePath (Join-Path $FtDir 'saves\quantize_gguf.log')
if ($LASTEXITCODE -ne 0) { Write-Host "[ERROR] 量化失败（exit=$LASTEXITCODE）" -ForegroundColor Red; exit 1 }
Write-Host "量化完成：$outFile（$([math]::Round((Get-Item $outFile).Length / 1MB, 1)) MB）" -ForegroundColor Green