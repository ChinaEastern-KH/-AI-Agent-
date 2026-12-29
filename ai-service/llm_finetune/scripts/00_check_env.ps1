# ============================================================
# 00 环境自检（在 4070 Laptop 机器上先跑这个）
# 用法：powershell -ExecutionPolicy Bypass -File scripts\00_check_env.ps1
# ============================================================
$ErrorActionPreference = 'Continue'
Write-Host '=== 1. GPU / 驱动 ===' -ForegroundColor Cyan
if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
    nvidia-smi --query-gpu=name,memory.total,memory.used,driver_version --format=csv,noheader
} else {
    Write-Host '[WARN] 未找到 nvidia-smi：请先安装 NVIDIA 驱动（4070 Laptop 应可见 8GB 显存）' -ForegroundColor Yellow
}

Write-Host "`n=== 2. Python / LLaMA-Factory ===" -ForegroundColor Cyan
python --version
$lf = Get-Command llamafactory-cli -ErrorAction SilentlyContinue
if ($lf) { Write-Host "llamafactory-cli: $($lf.Source)" } else {
    Write-Host '[WARN] 未找到 llamafactory-cli：pip install llamafactory 或 git clone LLaMA-Factory 后 pip install -e .' -ForegroundColor Yellow
}

Write-Host "`n=== 3. PyTorch CUDA / bitsandbytes ===" -ForegroundColor Cyan
python -c "import torch; print('torch', torch.__version__, 'cuda_available=', torch.cuda.is_available(), 'device=', torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'cpu')" 2>&1
python -c "import bitsandbytes as bnb; print('bitsandbytes', bnb.__version__)" 2>&1

Write-Host "`n=== 4. 数据文件 ===" -ForegroundColor Cyan
$ft = Split-Path -Parent $PSScriptRoot
foreach ($f in @('data\train.json', 'data\val.json', 'data\dataset_info.json', 'configs\qwen3b_qlora_4070.yaml', 'configs\qwen3b_export.yaml')) {
    $p = Join-Path $ft $f
    if (Test-Path $p) { Write-Host "[OK] $f  ($([math]::Round((Get-Item $p).Length / 1KB, 1)) KB)" -ForegroundColor Green }
    else { Write-Host "[MISSING] $f" -ForegroundColor Red }
}

Write-Host "`n=== 5. 磁盘与内存 ===" -ForegroundColor Cyan
Get-PSDrive -PSProvider FileSystem | Where-Object { $_.Name -in @('C', 'D') } | ForEach-Object {
    Write-Host ("盘 {0}: 可用 {1} GB" -f $_.Name, [math]::Round($_.Free / 1GB, 1))
}
$os = Get-CimInstance Win32_OperatingSystem
Write-Host ("物理内存: 总计 {0} GB / 可用 {1} GB" -f [math]::Round($os.TotalVisibleMemorySize / 1MB, 1), [math]::Round($os.FreePhysicalMemory / 1MB, 1))
Write-Host "`n提示：Qwen2.5-3B-Instruct 首次训练会从 HuggingFace / ModelScope 下载约 6GB 权重，请留足 D 盘空间与网络。" -ForegroundColor DarkGray