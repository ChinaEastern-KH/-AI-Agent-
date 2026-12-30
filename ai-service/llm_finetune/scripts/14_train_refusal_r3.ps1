# ============================================================
# 14 拒答补训全流程（r3）：数据 → QLoRA 训练 → 合并导出 → GGUF F16 → Q4_K_M → OpenVINO int4
# 前置：RTX 4070 Laptop（>=8GB 显存）；MySQL 3307 已启动；训练环境 .runtime\llm-venv（llamafactory 0.9.5）
#       r2 合并权重 ai-service\llm_finetune\models\aiops-qwen3b-merged 存在
# 用法：powershell -ExecutionPolicy Bypass -File scripts\14_train_refusal_r3.ps1
#       可选跳过：-SkipData / -SkipTrain / -SkipExport / -SkipGguf / -SkipOv
# 产物（不覆盖当前线上 r2 权重，激活用 15_activate_r3_reeval.ps1）：
#   data_r3\                                  558 条（train 504 / val 54，含 65 条拒答）
#   saves\qwen3b-aiops-qlora-r3\               r3 LoRA 适配器
#   models\aiops-qwen3b-merged-r3\             合并 HF 权重
#   models\aiops-qwen3b-f16-r3.gguf            GGUF F16
#   models\aiops-qwen3b-q4_k_m-r3.gguf         GGUF Q4_K_M（llama.cpp 用）
#   models\aiops-qwen3b-ov-int4-r3\            OpenVINO int4（OpenVINO 用）
# 日志：.runtime\logs\r3_*.log
# 耗时参考：训练约 30 分钟；合并 1~2 分钟；GGUF 转换 1~3 分钟；量化 1~2 分钟；OV 导出 5~10 分钟
# ============================================================
param(
    [switch]$SkipData,
    [switch]$SkipTrain,
    [switch]$SkipExport,
    [switch]$SkipGguf,
    [switch]$SkipOv
)
$ErrorActionPreference = 'Stop'
$FtDir = Split-Path -Parent $PSScriptRoot
$AiDir = Split-Path -Parent $FtDir
$Repo = Split-Path -Parent $AiDir
$LogDir = Join-Path $Repo '.runtime\logs'
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$pyData = Join-Path $Repo '.runtime\venv\Scripts\python.exe'
$pyLlm = Join-Path $Repo '.runtime\llm-venv\Scripts\python.exe'
$llamaFactory = Join-Path $Repo '.runtime\llm-venv\Scripts\llamafactory-cli.exe'
$ovOptimum = Join-Path $Repo '.runtime\ov-venv\Scripts\optimum-cli.exe'
$convertPy = Join-Path $Repo '.runtime\llm\llama.cpp\convert_hf_to_gguf.py'
$quantizeExe = Join-Path $Repo '.runtime\llm\llama-cpu\llama-quantize.exe'
$dataR3 = Join-Path $FtDir 'data_r3'
$adapterR3 = Join-Path $FtDir 'saves\qwen3b-aiops-qlora-r3'
$mergedR2 = Join-Path $FtDir 'models\aiops-qwen3b-merged'
$mergedR3 = Join-Path $FtDir 'models\aiops-qwen3b-merged-r3'
$f16R3 = Join-Path $FtDir 'models\aiops-qwen3b-f16-r3.gguf'
$q4R3 = Join-Path $FtDir 'models\aiops-qwen3b-q4_k_m-r3.gguf'
$ovR3 = Join-Path $FtDir 'models\aiops-qwen3b-ov-int4-r3'
Set-Location $FtDir

function Assert-File([string]$path, [string]$hint) {
    if (-not (Test-Path $path)) { Write-Host "[ERROR] 缺少 $path（$hint）" -ForegroundColor Red; exit 1 }
}

Write-Host '=== [1/6] 构建 r3 拒答补训数据集（493 → 558，追加 65 条拒答） ===' -ForegroundColor Cyan
if ($SkipData) {
    Write-Host '[SKIP] -SkipData：使用已有 data_r3'
} else {
    Assert-File $pyData '请确认 .runtime\venv 存在'
    & $pyData -X utf8 (Join-Path $FtDir 'build_refusal_samples.py') 2>&1 | Tee-Object -FilePath (Join-Path $LogDir 'r3_build_data.log')
    if ($LASTEXITCODE -ne 0) { Write-Host '[ERROR] 拒答数据集构建失败' -ForegroundColor Red; exit 1 }
}
Assert-File (Join-Path $dataR3 'train.json') '先运行 build_refusal_samples.py'

Write-Host '=== [2/6] QLoRA 训练（r3，configs\qwen3b_qlora_4070_r3.yaml，2 epochs） ===' -ForegroundColor Cyan
if ($SkipTrain) {
    Write-Host '[SKIP] -SkipTrain：使用已有适配器'
} else {
    Assert-File $llamaFactory '请确认 .runtime\llm-venv 已安装 llamafactory'
    Assert-File (Join-Path $mergedR2 'config.json') '缺少 r2 合并权重 models\aiops-qwen3b-merged'
    $env:PYTHONUTF8 = '1'; $env:PYTHONUNBUFFERED = '1'
    & $llamaFactory train (Join-Path 'configs' 'qwen3b_qlora_4070_r3.yaml') 2>&1 | Tee-Object -FilePath (Join-Path $LogDir 'r3_train.log')
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[ERROR] r3 训练失败（exit=$LASTEXITCODE）。排错：" -ForegroundColor Red
        Write-Host '  1) CUDA OOM：把 configs\qwen3b_qlora_4070_r3.yaml 的 cutoff_len 改为 768（其余不动）后重跑'
        Write-Host '  2) 显存被占：关闭占显存的游戏/应用后重跑'
        exit 1
    }
}
Assert-File (Join-Path $adapterR3 'adapter_config.json') '缺少 r3 适配器 saves\qwen3b-aiops-qlora-r3'

Write-Host '=== [3/6] 合并导出 r3 HF 权重（configs\qwen3b_export_r3.yaml） ===' -ForegroundColor Cyan
if ($SkipExport) {
    Write-Host '[SKIP] -SkipExport'
} else {
    & $llamaFactory export (Join-Path 'configs' 'qwen3b_export_r3.yaml') 2>&1 | Tee-Object -FilePath (Join-Path $LogDir 'r3_export_merge.log')
    if ($LASTEXITCODE -ne 0) { Write-Host '[ERROR] r3 合并导出失败' -ForegroundColor Red; exit 1 }
}
Assert-File (Join-Path $mergedR3 'config.json') '缺少 models\aiops-qwen3b-merged-r3'

Write-Host '=== [4/6] 转换 GGUF F16 → 量化 Q4_K_M ===' -ForegroundColor Cyan
if ($SkipGguf) {
    Write-Host '[SKIP] -SkipGguf'
} else {
    Assert-File $pyLlm '请确认 .runtime\llm-venv 存在'
    Assert-File $convertPy '缺少 llama.cpp 源码 convert_hf_to_gguf.py'
    Assert-File $quantizeExe '缺少 llama-quantize.exe'
    & $pyLlm (Join-Path $convertPy) $mergedR3 --outfile $f16R3 --outtype f16 2>&1 | Tee-Object -FilePath (Join-Path $LogDir 'r3_convert_gguf.log')
    if ($LASTEXITCODE -ne 0) { Write-Host '[ERROR] GGUF 转换失败' -ForegroundColor Red; exit 1 }
    & $quantizeExe $f16R3 $q4R3 Q4_K_M 2>&1 | Tee-Object -FilePath (Join-Path $LogDir 'r3_quantize_gguf.log')
    if ($LASTEXITCODE -ne 0) { Write-Host '[ERROR] GGUF 量化失败' -ForegroundColor Red; exit 1 }
}
Assert-File $q4R3 '缺少 Q4_K_M GGUF'

Write-Host '=== [5/6] 导出 OpenVINO int4（ov-venv optimum-cli） ===' -ForegroundColor Cyan
if ($SkipOv) {
    Write-Host '[SKIP] -SkipOv'
} else {
    Assert-File $ovOptimum '缺少 .runtime\ov-venv（optimum-cli）'
    $env:HF_HUB_OFFLINE = '1'; $env:CUDA_VISIBLE_DEVICES = ''
    & $ovOptimum export openvino --model $mergedR3 --trust-remote-code --task text-generation-with-past --weight-format int4 --group-size 128 --ratio 1.0 $ovR3 2>&1 | Tee-Object -FilePath (Join-Path $LogDir 'r3_export_ov.log')
    if ($LASTEXITCODE -ne 0) { Write-Host '[ERROR] OpenVINO int4 导出失败' -ForegroundColor Red; exit 1 }
}
Assert-File (Join-Path $ovR3 'openvino_model.bin') '缺少 OpenVINO int4 产物目录'

Write-Host '=== [6/6] 汇总 ===' -ForegroundColor Green
foreach ($f in @($q4R3, $f16R3)) {
    if (Test-Path $f) { Write-Host ("  {0}  {1} MB" -f (Split-Path $f -Leaf), [math]::Round((Get-Item $f).Length / 1MB, 1)) }
}
if (Test-Path $ovR3) {
    $sum = (Get-ChildItem $ovR3 -Recurse -File | Measure-Object Length -Sum).Sum
    Write-Host ("  {0}\  {1} MB" -f (Split-Path $ovR3 -Leaf), [math]::Round($sum / 1MB, 1))
}
Write-Host ''
Write-Host '[OK] r3 训练与导出完成（尚未替换线上权重）。下一步激活并双后端复评：' -ForegroundColor Green
Write-Host '  powershell -ExecutionPolicy Bypass -File scripts\15_activate_r3_reeval.ps1'
