# ============================================================
# 停止本项目启动的全部服务（前端 5173 / AI 8000 / 后端 8080 / 项目 MySQL 3307 / 本地大模型 llama-server 11434 / OpenVINO 11435 / Neo4j 图谱 7687）
# 不影响系统自带 Redis 与系统 MySQL(3306)
# 用法： powershell -ExecutionPolicy Bypass -File scripts\stop-all.ps1
# ============================================================
$ports = @(5173, 8000, 11434, 11435, 8080, 3307, 7687)
foreach ($p in $ports) {
    $conns = Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue
    if ($conns) {
        $pids = $conns | Select-Object -ExpandProperty OwningProcess -Unique
        foreach ($procId in $pids) {
            $proc = Get-Process -Id $procId -ErrorAction SilentlyContinue
            if ($proc) {
                Write-Host "停止端口 $p 对应进程 $($proc.ProcessName) (PID $procId)"
                Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
            }
        }
    } else {
        Write-Host "端口 $p 未被占用"
    }
}
Write-Host '已停止。'