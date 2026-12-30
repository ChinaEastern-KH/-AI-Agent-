# ============================================================
# 07（兼容别名）恢复本地 llama.cpp 默认配置并重启 AI 服务
# 说明：2026-12-31 起全面使用本地大模型，不再恢复任何云端配置；
#       本脚本保留旧名称以兼容历史命令，等价于 11_switch_env_llama.ps1（切回 :11434 本地微调模型）。
# 用法：powershell -ExecutionPolicy Bypass -File scripts\07_switch_env_back.ps1 [-NoRestart]
# ============================================================
param([switch]$NoRestart)
$ErrorActionPreference = 'Stop'
$target = Join-Path $PSScriptRoot '11_switch_env_llama.ps1'
if (-not (Test-Path $target)) { Write-Host "[ERROR] 未找到 $target" -ForegroundColor Red; exit 1 }
$psArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $target)
if ($NoRestart) { $psArgs += '-NoRestart' }
& powershell.exe @psArgs
exit $LASTEXITCODE
