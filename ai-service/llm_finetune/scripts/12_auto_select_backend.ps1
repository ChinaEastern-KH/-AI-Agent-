# ============================================================
# 12 自动探测硬件并选择本地 LLM 推理后端
# 规则（NVIDIA 优先）：
#   1) 检测到 NVIDIA GPU            -> llama.cpp / Qwen（CUDA GPU，:11434；CUDA 版缺失时回退 CPU 版并提示）
#   2) 无 NVIDIA 但检测到 Intel CPU/显卡 -> OpenVINO（:11435）
#   3) 两者都没有                    -> 回退 llama.cpp CPU（:11434）
#   说明：同时有 Intel 与 NVIDIA 时按 NVIDIA 优先走 llama.cpp；OpenVINO 模型或环境缺失时回退 llama.cpp。
# 用法：
#   powershell -ExecutionPolicy Bypass -File scripts\12_auto_select_backend.ps1 -CheckOnly
#   powershell -ExecutionPolicy Bypass -File scripts\12_auto_select_backend.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\12_auto_select_backend.ps1 -Backend openvino   # 强制演示
#   -NoRestart：只启动模型服务并写 .env，不重启 AI 服务（启动脚本 start-all 里用）
# ============================================================
param(
    [ValidateSet('auto', 'openvino', 'llama')]
    [string]$Backend = 'auto',
    [switch]$CheckOnly,
    [switch]$SelfTest,
    [switch]$NoRestart
)
$ErrorActionPreference = 'Stop'
$FtDir = Split-Path -Parent $PSScriptRoot
$Repo = Split-Path -Parent (Split-Path -Parent $FtDir)
$LlamaScripts = $PSScriptRoot

function Select-LlmBackend([bool]$hasIntel, [bool]$hasNvidia, [string]$manual) {
    if ($manual -ne 'auto') {
        return @($manual, "手动指定 -Backend $manual")
    }
    if ($hasNvidia) {
        if ($hasIntel) { return @('llama', '检测到 NVIDIA GPU（同时有 Intel，按 NVIDIA 优先）→ llama.cpp / Qwen（CUDA GPU）') }
        return @('llama', '检测到 NVIDIA GPU（无 Intel）→ llama.cpp / Qwen（CUDA GPU）')
    }
    if ($hasIntel) {
        return @('openvino', '未检测到 NVIDIA，检测到 Intel CPU/显卡 → OpenVINO')
    }
    return @('llama', '未检测到 NVIDIA 也未检测到 Intel → 回退 llama.cpp CPU')
}

if ($SelfTest) {
    $cases = @(
        @{ intel = $true;  nvidia = $true;  expect = 'llama' },
        @{ intel = $false; nvidia = $true;  expect = 'llama' },
        @{ intel = $true;  nvidia = $false; expect = 'openvino' },
        @{ intel = $false; nvidia = $false; expect = 'llama' }
    )
    $fail = 0
    foreach ($c in $cases) {
        $got = (Select-LlmBackend -hasIntel $c.intel -hasNvidia $c.nvidia -manual 'auto')[0]
        $ok = ($got -eq $c.expect)
        if (-not $ok) { $fail++ }
        Write-Host ("SelfTest intel={0} nvidia={1} -> {2} (expect {3}) {4}" -f $c.intel, $c.nvidia, $got, $c.expect, $(if ($ok) { 'PASS' } else { 'FAIL' }))
    }
    $manualOv = (Select-LlmBackend -hasIntel $true -hasNvidia $true -manual 'openvino')[0]
    if ($manualOv -ne 'openvino') { $fail++; Write-Host 'SelfTest manual openvino FAIL' } else { Write-Host 'SelfTest manual openvino PASS' }
    if ($fail -gt 0) { exit 1 }
    Write-Host 'SelfTest ALL PASS'
    exit 0
}

# ---- 1. 硬件探测 ----
$cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
$gpus = @(Get-CimInstance Win32_VideoController | Select-Object Name,DriverVersion)
$gpuNames = @($gpus | ForEach-Object { $_.Name })
$hasIntelCpu = ($cpu.Manufacturer -match 'GenuineIntel|Intel') -or ($cpu.Name -match 'Intel')
$hasIntelGpu = [bool]($gpuNames | Where-Object { $_ -match 'Intel' })
$hasIntel = $hasIntelCpu -or $hasIntelGpu
$hasNvidia = [bool]($gpuNames | Where-Object { $_ -match 'NVIDIA' })
$nvidiaSmiInfo = ''
$smiPath = $null
$smi = Get-Command nvidia-smi.exe -ErrorAction SilentlyContinue
if ($smi) { $smiPath = $smi.Source }
elseif (Test-Path 'C:\Windows\System32\nvidia-smi.exe') { $smiPath = 'C:\Windows\System32\nvidia-smi.exe' }
if ($smiPath) {
    try {
        $out = & $smiPath '--query-gpu=name,memory.total' '--format=csv,noheader' 2>$null
        if ($LASTEXITCODE -eq 0 -and $out) {
            $hasNvidia = $true
            $nvidiaSmiInfo = ($out | Out-String).Trim()
        }
    } catch { }
}

# ---- 2. 选择后端 ----
$verdict = Select-LlmBackend -hasIntel $hasIntel -hasNvidia $hasNvidia -manual $Backend
$selected = $verdict[0]
$reason = $verdict[1]

$ovPy = Join-Path $Repo '.runtime\ov-venv\Scripts\python.exe'
$ovModel = Join-Path $FtDir 'models\aiops-qwen3b-ov-int4'
$ggufModel = Join-Path $FtDir 'models\aiops-qwen3b-q4_k_m.gguf'
$oldGgufModel = Join-Path $Repo '.runtime\llm\models\qwen2.5-3b-instruct-q4_k_m.gguf'
$llamaCudaExe = Join-Path $Repo '.runtime\llm\llama-cuda\llama-server.exe'
$llamaCpuExe = Join-Path $Repo '.runtime\llm\llama-cpu\llama-server.exe'
$hasGguf = (Test-Path $ggufModel) -or (Test-Path $oldGgufModel)
$llamaCudaReady = $false
if ($hasNvidia -and $hasGguf -and (Test-Path $llamaCudaExe)) {
    try {
        $devOut = (& $llamaCudaExe --list-devices 2>&1 | Out-String)
        $llamaCudaReady = ($LASTEXITCODE -eq 0 -and $devOut -match 'CUDA\d*:')
    } catch { $llamaCudaReady = $false }
}
$llamaExe = if ($hasNvidia -and $llamaCudaReady) { $llamaCudaExe } else { $llamaCpuExe }
$ovReady = (Test-Path $ovPy) -and (Test-Path $ovModel)
$llamaReady = (Test-Path $llamaExe) -and $hasGguf

$fallbackNote = ''
if ($selected -eq 'openvino' -and -not $ovReady) {
    $fallbackNote = "OpenVINO 环境或模型缺失（$ovPy / $ovModel），回退 llama.cpp"
    $selected = 'llama'
}
if ($selected -eq 'llama' -and -not $llamaReady -and $ovReady -and $hasIntel) {
    $fallbackNote = 'llama.cpp 可执行文件或 GGUF 缺失，回退 OpenVINO'
    $selected = 'openvino'
}
if ($selected -eq 'llama' -and -not $llamaReady) {
    $fallbackNote = "llama.cpp 可执行文件或 GGUF 缺失（$llamaExe / $ggufModel）"
    $llamaExe = if ($hasNvidia) { $llamaCudaExe } else { $llamaCpuExe }
}
if ($selected -eq 'llama' -and $hasNvidia -and -not $llamaCudaReady -and -not $fallbackNote) {
    $fallbackNote = "检测到 NVIDIA，但 CUDA 版 llama-server 不可用（$llamaCudaExe），回退 llama.cpp CPU（未使用 GPU）"
}
$llamaGpu = ($selected -eq 'llama' -and $hasNvidia -and $llamaCudaReady)

Write-Host '================ 本地 LLM 后端自动探测 ================' -ForegroundColor Cyan
Write-Host "CPU        : $($cpu.Name)（$($cpu.NumberOfCores) 核 / $($cpu.NumberOfLogicalProcessors) 线程）"
Write-Host "GPU        : $($gpuNames -join ' | ')"
if ($nvidiaSmiInfo) { Write-Host "nvidia-smi : $($nvidiaSmiInfo -replace "`r?`n", ' ; ')" }
Write-Host "Intel      : CPU=$hasIntelCpu, GPU=$hasIntelGpu"
Write-Host "NVIDIA     : $hasNvidia"
Write-Host "llama.cpp  : $(if ($llamaGpu) { 'CUDA GPU 可用（' + $llamaCudaExe + '）' } elseif ($hasNvidia) { 'CUDA 版不可用，将回退 CPU 版' } else { 'CPU 版' })"
Write-Host "判定依据   : $reason"
if ($fallbackNote) { Write-Host "回退说明   : $fallbackNote" -ForegroundColor Yellow }
Write-Host "最终选择   : $selected" -ForegroundColor Green
Write-Host '======================================================='
if ($CheckOnly) {
    # 输出机器可读结果便于脚本/测试解析
    [pscustomobject]@{
        backend = $selected
        hasNvidia = $hasNvidia
        hasIntel = $hasIntel
        hasIntelCpu = $hasIntelCpu
        hasIntelGpu = $hasIntelGpu
        ovReady = $ovReady
        llamaReady = $llamaReady
        llamaCudaReady = $llamaCudaReady
        llamaGpu = $llamaGpu
        llamaExe = $llamaExe
        reason = $reason
        fallback = $fallbackNote
    } | ConvertTo-Json -Compress
    exit 0
}

if ($selected -eq 'llama' -and -not $llamaReady) {
    Write-Host '[ERROR] llama.cpp 不可用且无回退后端：请确认 .runtime\llm\llama-cuda|llama-cpu\llama-server.exe 与 models\aiops-qwen3b-q4_k_m.gguf 存在。' -ForegroundColor Red
    exit 1
}

$psExe = 'powershell.exe'
function Invoke-ChildScript([string]$scriptName, [string[]]$extraArgs = @()) {
    $path = Join-Path $LlamaScripts $scriptName
    if (-not (Test-Path $path)) { throw "脚本不存在：$path" }
    & $psExe -NoProfile -ExecutionPolicy Bypass -File $path @extraArgs
    if ($LASTEXITCODE -ne 0) { throw "$scriptName 执行失败（exit=$LASTEXITCODE）" }
}

# ---- 3. 启动对应模型服务 ----
if ($selected -eq 'openvino') {
    Invoke-ChildScript '09_start_ov_server.ps1'
    $healthUrl = 'http://127.0.0.1:8000/health'
    $expectPattern = 'aiops-qwen3b-ov-int4@http://127.0.0.1:11435/v1'
    $switchScript = '10_switch_env_openvino.ps1'
} else {
    $llamaDevice = if ($llamaGpu) { 'cuda' } else { 'cpu' }
    if (Test-Path $ggufModel) {
        Invoke-ChildScript '05_start_llama_server.ps1' @('-Device', $llamaDevice)
    } else {
        Invoke-ChildScript '05_start_llama_server.ps1' @('-ModelPath', $oldGgufModel, '-Device', $llamaDevice)
    }
    $healthUrl = 'http://127.0.0.1:8000/health'
    $expectPattern = 'aiops-qwen3b-local@http://127.0.0.1:11434/v1'
    $switchScript = '11_switch_env_llama.ps1'
}

# ---- 4. 已匹配则跳过重启；否则切换 .env 并重启 AI ----
$alreadyOk = $false
try {
    $h = (Invoke-WebRequest $healthUrl -TimeoutSec 5 -UseBasicParsing).Content
    if ($h -match [regex]::Escape($expectPattern)) { $alreadyOk = $true }
} catch { }

if ($alreadyOk) {
    Write-Host "[OK] AI 服务已在 $selected 后端上，无需重启。" -ForegroundColor Green
    exit 0
}
if ($NoRestart) {
    Invoke-ChildScript $switchScript @('-NoRestart')
    Write-Host "[OK] 已写入 .env（$selected），AI 服务由启动脚本随后启动。" -ForegroundColor Green
    exit 0
}
Invoke-ChildScript $switchScript
Write-Host "[OK] 已自动切换到 $selected 后端并重启 AI 服务。" -ForegroundColor Green