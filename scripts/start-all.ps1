# ============================================================
# 一键启动：MySQL(3307) -> Redis(6379, 系统已有) -> Neo4j 图谱(7687, neo4j-harness 内嵌 JVM) -> 后端(8080) -> 本地大模型 llama-server(11434, 可选) -> AI 服务(8000) -> 前端(5173)
# 用法： powershell -ExecutionPolicy Bypass -File scripts\start-all.ps1
# ============================================================
$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $PSScriptRoot
$Logs = Join-Path $Root '.runtime\logs'
New-Item -ItemType Directory -Force -Path $Logs | Out-Null

$MysqlBin = 'C:\Program Files\MySQL\MySQL Server 8.0\bin'
$Python = 'D:\program files\python\python.exe'
if (-not (Test-Path $Python)) { $Python = (Get-Command python -ErrorAction SilentlyContinue).Source }
$Java = 'D:\program files\jdk17\bin\java.exe'
if (-not (Test-Path $Java)) { $Java = (Get-Command java -ErrorAction SilentlyContinue).Source }

function Test-Port([int]$Port) {
    return [bool](Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
}

function Wait-Http([string]$Url, [int]$Seconds, [string]$Name) {
    for ($i = 0; $i -lt $Seconds; $i += 2) {
        try {
            $r = Invoke-WebRequest -Uri $Url -TimeoutSec 4 -UseBasicParsing -ErrorAction Stop
            if ($r.StatusCode -eq 200) { return $true }
        } catch { }
        Start-Sleep -Seconds 2
    }
    Write-Host "[WARN] $Name 在 $Seconds 秒内未就绪：$Url" -ForegroundColor Yellow
    return $false
}

Write-Host '=== 1/7 MySQL (3307) ==='
if (Test-Port 3307) {
    Write-Host 'MySQL 已在运行'
} else {
    $dataDir = Join-Path $Root '.runtime\mysql\data'
    $mysqld = Join-Path $MysqlBin 'mysqld.exe'
    if (-not (Test-Path $dataDir)) {
        Write-Host '首次运行：初始化 MySQL 数据目录…'
        New-Item -ItemType Directory -Force -Path $dataDir | Out-Null
        & $mysqld --no-defaults '--initialize-insecure' "--datadir=$dataDir" | Out-Null
    }
    $args = "--no-defaults `"--basedir=C:\Program Files\MySQL\MySQL Server 8.0`" `"--datadir=$dataDir`" --port=3307 --bind-address=127.0.0.1 --character-set-server=utf8mb4"
    Start-Process -FilePath $mysqld -ArgumentList $args -WindowStyle Hidden -RedirectStandardOutput (Join-Path $Logs 'mysql.out.log') -RedirectStandardError (Join-Path $Logs 'mysql.err.log') | Out-Null
    for ($i = 0; $i -lt 30; $i++) { if (Test-Port 3307) { break }; Start-Sleep -Seconds 1 }
    if (Test-Port 3307) { Write-Host 'MySQL 已启动' } else { Write-Host '[ERROR] MySQL 启动失败，见 .runtime\logs\mysql.err.log' -ForegroundColor Red }
}

Write-Host '=== 2/7 Redis (6379) ==='
if (Test-Port 6379) {
    Write-Host 'Redis 已在运行'
} else {
    $redis = (Get-Command redis-server -ErrorAction SilentlyContinue).Source
    if ($redis) {
        Start-Process -FilePath $redis -WindowStyle Hidden | Out-Null
        Start-Sleep -Seconds 2
        if (Test-Port 6379) { Write-Host 'Redis 已启动' } else { Write-Host '[WARN] Redis 启动失败，后端缓存与降级将不可用' -ForegroundColor Yellow }
    } else {
        Write-Host '[WARN] 未检测到 Redis，请先启动本机 redis-server（默认 6379、无密码）' -ForegroundColor Yellow
    }
}

Write-Host '=== 3/7 Neo4j 知识图谱（neo4j-harness 内嵌 JVM，Bolt 7687，无鉴权）==='
if (Test-Port 7687) {
    Write-Host 'Neo4j 已在运行'
} else {
    $n4jJar = Join-Path $Root '.runtime\neo4j-server\target\neo4j-harness-server-1.0.0.jar'
    $n4jData = Join-Path $Root '.runtime\neo4j\data'
    if (Test-Path $n4jJar) {
        New-Item -ItemType Directory -Force -Path $n4jData | Out-Null
        Start-Process -FilePath $Java -ArgumentList '-Xms256m', '-Xmx768m', '-jar', "`"$n4jJar`"", "`"$n4jData`"", '7687' -WindowStyle Hidden -RedirectStandardOutput (Join-Path $Logs 'neo4j.out.log') -RedirectStandardError (Join-Path $Logs 'neo4j.err.log') | Out-Null
        Write-Host 'Neo4j 启动中（加载图数据约需 5~15 秒）…'
        $n4jOk = $false
        for ($i = 0; $i -lt 60; $i++) { if (Test-Port 7687) { $n4jOk = $true; break }; Start-Sleep -Seconds 1 }
        if ($n4jOk) { Write-Host 'Neo4j 已启动' } else { Write-Host '[WARN] Neo4j 未在 60 秒内就绪，AI 服务将自动降级为纯向量检索（见 .runtime\logs\neo4j.out.log）' -ForegroundColor Yellow }
    } else {
        Write-Host '[SKIP] 未找到 .runtime\neo4j-server\target\neo4j-harness-server-1.0.0.jar，图谱增强检索不可用（AI 服务自动降级）' -ForegroundColor Yellow
    }
}

Write-Host '=== 4/7 后端 Spring Boot (8080) ==='
if (Test-Port 8080) {
    Write-Host '后端已在运行'
} else {
    $jar = Join-Path $Root 'backend\target\aiops-backend-1.0.0.jar'
    if (-not (Test-Path $jar)) {
        Write-Host '未找到 jar，先执行 Maven 打包…'
        Push-Location (Join-Path $Root 'backend')
        & mvn -q -DskipTests package
        Pop-Location
    }
    if (Test-Path $jar) {
        Start-Process -FilePath $Java -ArgumentList '-jar', "`"$jar`"" -WorkingDirectory (Join-Path $Root 'backend') -WindowStyle Hidden -RedirectStandardOutput (Join-Path $Logs 'backend.out.log') -RedirectStandardError (Join-Path $Logs 'backend.err.log') | Out-Null
        if (Wait-Http 'http://127.0.0.1:8080/api/system/health' 90 '后端') { Write-Host '后端已启动' }
    } else {
        Write-Host '[ERROR] 后端 jar 不存在，且 Maven 打包失败' -ForegroundColor Red
    }
}

Write-Host '=== 5/7 本地大模型 llama-server (11434，可选) ==='
if (Test-Port 11434) {
    Write-Host '本地大模型已在运行'
} else {
    $llamaExe = Join-Path $Root '.runtime\llm\llama-cpu\llama-server.exe'
    $llamaModel = Join-Path $Root '.runtime\llm\models\qwen2.5-3b-instruct-q4_k_m.gguf'
    if ((Test-Path $llamaExe) -and (Test-Path $llamaModel)) {
        Start-Process -FilePath $llamaExe -ArgumentList '-m', "`"$llamaModel`"", '--host', '127.0.0.1', '--port', '11434', '-c', '4096', '-t', '8', '--no-warmup' -WindowStyle Hidden -RedirectStandardOutput (Join-Path $Logs 'llama-server.out.log') -RedirectStandardError (Join-Path $Logs 'llama-server.err.log') | Out-Null
        Write-Host '本地大模型启动中（加载 3B 模型约需 10~30 秒）…'
        if (Wait-Http 'http://127.0.0.1:11434/health' 120 'llama-server') { Write-Host '本地大模型已启动' }
    } else {
        Write-Host '[SKIP] 未找到 .runtime\llm 下的 llama-server / 模型文件，AI 生成按 ai-service\.env 的 LLM 配置执行（未配置则走抽取式）' -ForegroundColor Yellow
    }
}

Write-Host '=== 6/7 AI 服务 FastAPI (8000) ==='
if (Test-Port 8000) {
    Write-Host 'AI 服务已在运行'
} else {
    $env:HF_ENDPOINT = 'https://hf-mirror.com'
$env:HF_HUB_OFFLINE = '1'   # 模型已缓存到本机，离线加载避免启动时访问 huggingface 重试卡顿
    $aiDir = Join-Path $Root 'ai-service'
    Start-Process -FilePath $Python -ArgumentList '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8000' -WorkingDirectory $aiDir -WindowStyle Hidden -RedirectStandardOutput (Join-Path $Logs 'ai.out.log') -RedirectStandardError (Join-Path $Logs 'ai.err.log') | Out-Null
    Write-Host 'AI 服务启动中（首次加载 m3e-base 模型约需 15~60 秒）…'
    if (Wait-Http 'http://127.0.0.1:8000/health' 180 'AI 服务') { Write-Host 'AI 服务已启动' }
}

Write-Host '=== 7/7 前端 Vue3 Vite (5173) ==='
if (Test-Port 5173) {
    Write-Host '前端已在运行'
} else {
    $feDir = Join-Path $Root 'frontend'
    if (-not (Test-Path (Join-Path $feDir 'node_modules'))) {
        Write-Host '首次运行：安装前端依赖 npm install…'
        Push-Location $feDir
        & npm install --no-audit --no-fund
        Pop-Location
    }
    $cmd = "npm run dev -- --host 127.0.0.1 --port 5173 > `"$Logs\frontend.out.log`" 2> `"$Logs\frontend.err.log`""
    Start-Process -FilePath 'cmd.exe' -ArgumentList '/c', $cmd -WorkingDirectory $feDir -WindowStyle Hidden | Out-Null
    if (Wait-Http 'http://127.0.0.1:5173/' 60 '前端') { Write-Host '前端已启动' }
}

Write-Host ''
Write-Host '================ 访问入口 ================'
Write-Host ' 管理后台   : http://127.0.0.1:5173    （账号 admin / 123456）'
Write-Host ' 后端接口   : http://127.0.0.1:8080/api/system/health'
Write-Host ' AI 服务    : http://127.0.0.1:8000/health'
Write-Host ' 知识图谱   : bolt://127.0.0.1:7687（Neo4j harness，查看统计 GET /api/ai/graph/stats）'
Write-Host ' 微信小程序 : 微信开发者工具导入 miniprogram 目录（勾选“不校验合法域名”）'
Write-Host '========================================='
try {
    $h = Invoke-RestMethod 'http://127.0.0.1:8080/api/system/health' -TimeoutSec 5
    Write-Host ("健康检查: " + ($h.data | ConvertTo-Json -Compress))
} catch { }