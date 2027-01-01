# ============================================================
# 一键启动：MySQL(3307) -> Redis(6379, 可选降级) -> Neo4j 图谱(7687, 可选) -> 后端(8080) -> 本地大模型(自动探测：NVIDIA→llama.cpp 11434 / 仅 Intel→OpenVINO 11435) -> AI 服务(8000) -> 前端(5173)
# 用法：在终端执行 scripts\start-all.ps1
# 说明：自动探测 .runtime\tools 下的便携 JDK17 / Maven / MySQL / Redis 与 .runtime\venv 虚拟环境；
#       中文项目路径通过 NTFS 目录联接映射为纯 ASCII 路径供 MySQL 使用，避免 my_getopt / ANSI 编码乱码。
# ============================================================
$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $PSScriptRoot
$Logs = Join-Path $Root '.runtime\logs'
$Tools = Join-Path $Root '.runtime\tools'
New-Item -ItemType Directory -Force -Path $Logs | Out-Null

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

# ---- 自动探测 JDK 17 ----
$Java = $null
$jdkCandidates = @(
    (Join-Path $Tools 'jdk-17.0.2\bin\java.exe'),
    (Join-Path $Root '.runtime\tools\jdk17\bin\java.exe'),
    $(if ($env:JAVA_HOME) { Join-Path $env:JAVA_HOME 'bin\java.exe' }),
    'D:\program files\jdk17\bin\java.exe'
) | Where-Object { $_ }
foreach ($c in $jdkCandidates) { if (Test-Path $c) { $Java = $c; break } }
if (-not $Java) { $Java = (Get-Command java -ErrorAction SilentlyContinue).Source }
$JavaHomeDir = if ($Java) { Split-Path (Split-Path $Java -Parent) -Parent } else { $null }
if ($JavaHomeDir -and (Test-Path (Join-Path $JavaHomeDir 'javac.exe'))) { $env:JAVA_HOME = $JavaHomeDir }

# ---- 自动探测 Python 虚拟环境（优先依赖完整的 .runtime\venv） ----
function Test-PyReady([string]$PyExe) {
    if (-not (Test-Path $PyExe)) { return $false }
    & $PyExe -c "import fastapi, langchain_core, langchain_openai, pymysql" 2>$null | Out-Null
    return ($LASTEXITCODE -eq 0)
}
$Python = $null
foreach ($cand in @((Join-Path $Root '.runtime\venv\Scripts\python.exe'), (Join-Path $Root '.runtime\venv-lite\Scripts\python.exe'))) {
    if (Test-PyReady $cand) { $Python = $cand; break }
}
if (-not $Python) {
    $basePy = (Get-Command python -ErrorAction SilentlyContinue).Source
    if (-not $basePy) { throw '未找到 Python，请先安装 Python 3.11+ 并加入 PATH' }
    $venvDir = Join-Path $Root '.runtime\venv'
    if (-not (Test-Path (Join-Path $venvDir 'Scripts\python.exe'))) {
        Write-Host '首次运行：创建 Python 虚拟环境 .runtime\venv…'
        & $basePy -m venv $venvDir
    }
    $venvPy = Join-Path $venvDir 'Scripts\python.exe'
    Write-Host '安装 AI 服务 Python 依赖（阿里云镜像优先）…'
    & $venvPy -m pip install -i https://mirrors.aliyun.com/pypi/simple/ --default-timeout=120 -r (Join-Path $Root 'ai-service\requirements.txt') neo4j httpx
    if (-not (Test-PyReady $venvPy)) {
        & $venvPy -m pip install --default-timeout=120 -r (Join-Path $Root 'ai-service\requirements.txt') neo4j httpx
    }
    $Python = $venvPy
}

# ---- 自动探测 MySQL 目录 ----
$MysqlHome = $null
$mysqlDirs = @()
if (Test-Path $Tools) { $mysqlDirs = @(Get-ChildItem $Tools -Directory -Filter 'mysql-*' | Sort-Object Name -Descending | ForEach-Object { $_.FullName }) }
$mysqlDirs += 'C:\Program Files\MySQL\MySQL Server 8.0'
$mysqlDirs += 'C:\Program Files\MySQL\MySQL Server 8.4'
foreach ($d in $mysqlDirs) { if ($d -and (Test-Path (Join-Path $d 'bin\mysqld.exe'))) { $MysqlHome = $d; break } }
if (-not $MysqlHome) {
    $mCmd = (Get-Command mysqld.exe -ErrorAction SilentlyContinue).Source
    if ($mCmd) { $MysqlHome = Split-Path (Split-Path $mCmd -Parent) -Parent }
}

# ---- 自动探测 Redis ----
$RedisExe = $null
$redisLocal = Join-Path $Tools 'redis\redis-server.exe'
if (Test-Path $redisLocal) { $RedisExe = $redisLocal } else { $RedisExe = (Get-Command redis-server -ErrorAction SilentlyContinue).Source }

# ---- 为中文路径生成纯 ASCII 目录联接（供 MySQL basedir / datadir 使用） ----
# 注意：%LOCALAPPDATA% 在中文 Windows 用户名下含非 ASCII 字符（如 C:\Users\你爹\...），
#      MySQL 会把它解析成 ?? 导致启动失败；这里统一改用 C:\Users\Public（纯 ASCII、所有用户可写）。
function Get-AsciiJunction([string]$LinkName, [string]$TargetPath) {
    $publicRoot = if ($env:PUBLIC) { $env:PUBLIC } else { 'C:\Users\Public' }
    $asciiBase = Join-Path $publicRoot ('aiops-mysql-junction-' + $LinkName)
    $needCreate = $true
    if (Test-Path $asciiBase) {
        $item = Get-Item $asciiBase -Force
        $cur = if ($item.Target) { @($item.Target)[0] } else { $null }
        if ($cur -and ([IO.Path]::GetFullPath($cur).TrimEnd('\') -ieq [IO.Path]::GetFullPath($TargetPath).TrimEnd('\'))) {
            $needCreate = $false
        } else {
            # 旧联接指向了其他目录（例如旧的空数据目录）：只删除联接本身，不删除目标目录内容
            cmd /c rmdir "$asciiBase" | Out-Null
            if (Test-Path $asciiBase) { throw "无法更新目录联接（目标被占用？）：$asciiBase" }
        }
    }
    if ($needCreate) {
        New-Item -ItemType Junction -Path $asciiBase -Target $TargetPath | Out-Null
    }
    return ($asciiBase.Replace('\', '/'))
}

Write-Host '=== 1/7 MySQL (3307) ==='
if (Test-Port 3307) {
    Write-Host 'MySQL 已在运行'
} elseif (-not $MysqlHome) {
    Write-Host '[ERROR] 未找到 MySQL 服务端，请将便携 MySQL 解压到 .runtime\tools\mysql-* 或安装 MySQL 8.0' -ForegroundColor Red
} else {
    $dataDir = Join-Path $Root '.runtime\mysql\data'
    # 兼容旧版脚本把数据目录放在 %LOCALAPPDATA%\Temp\aiops-mysql\data 的情况：优先使用已存在 ai_ops 库的数据目录
    $legacyData = Join-Path $env:LOCALAPPDATA 'Temp\aiops-mysql\data'
    if (-not (Test-Path (Join-Path $dataDir 'ai_ops')) -and (Test-Path (Join-Path $legacyData 'ai_ops'))) {
        $dataDir = $legacyData
    }
    New-Item -ItemType Directory -Force -Path $dataDir | Out-Null
    $asciiHome = Get-AsciiJunction 'home' $MysqlHome
    $asciiData = Get-AsciiJunction 'data' $dataDir
    $publicRootDir = if ($env:PUBLIC) { $env:PUBLIC } else { 'C:\Users\Public' }
    $tmpDir = Join-Path $publicRootDir 'aiops-mysql-home'
    New-Item -ItemType Directory -Force -Path $tmpDir | Out-Null
    $iniPath = Join-Path $tmpDir 'my.ini'
    $ini = @(
        '[mysqld]',
        "basedir=$asciiHome",
        "datadir=$asciiData",
        'port=3307',
        'bind-address=127.0.0.1',
        'character-set-server=utf8mb4',
        "lc-messages-dir=$asciiHome/share/english",
        "log-error=$($tmpDir.Replace('\','/'))/mysqld.err"
    ) -join "`r`n"
    [System.IO.File]::WriteAllText($iniPath, $ini + "`r`n", [System.Text.Encoding]::ASCII)
    $iniArg = '--defaults-file=' + $iniPath.Replace('\', '/')
    # 注意：项目路径含中文时，必须通过 ASCII 目录联接下的 mysqld.exe 启动，否则 mysqld 解析 basedir 失败
    $mysqldExe = Join-Path $asciiHome 'bin\mysqld.exe'
    if (-not (Test-Path (Join-Path $dataDir 'mysql'))) {
        Write-Host '首次运行：初始化 MySQL 数据目录…'
        & $mysqldExe $iniArg '--initialize-insecure' | Out-Null
    }
    Start-Process -FilePath $mysqldExe -ArgumentList $iniArg -WindowStyle Hidden | Out-Null
    for ($i = 0; $i -lt 30; $i++) { if (Test-Port 3307) { break }; Start-Sleep -Seconds 1 }
    if (Test-Port 3307) { Write-Host 'MySQL 已启动' } else { Write-Host "[ERROR] MySQL 启动失败，见 $tmpDir\mysqld.err" -ForegroundColor Red }
}

# 非破坏式自动建表与种子数据（仅当 ai_ops 缺少业务表时执行）
if (Test-Port 3307 -and $MysqlHome) {
    $mysqlExe = Join-Path $MysqlHome 'bin\mysql.exe'
    $common = @('--no-defaults', '--host=127.0.0.1', '--port=3307', '--user=root', '--default-character-set=utf8mb4')
    if ($env:DB_PASSWORD) { $common += "--password=$($env:DB_PASSWORD)" }
    & $mysqlExe @common -e 'CREATE DATABASE IF NOT EXISTS ai_ops DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;' 2>$null
    $tblCnt = (& $mysqlExe @common -N -e "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='ai_ops' AND table_name='work_order';" 2>$null)
    if ([string]$tblCnt.Trim() -eq '0' -or [string]::IsNullOrWhiteSpace($tblCnt)) {
        Write-Host '检测到空数据库，自动导入 schema.sql 与 seed_base.sql…'
        $p1 = Start-Process -FilePath $mysqlExe -ArgumentList ($common + 'ai_ops') -RedirectStandardInput (Join-Path $Root 'sql\schema.sql') -NoNewWindow -Wait -PassThru
        $p2 = Start-Process -FilePath $mysqlExe -ArgumentList ($common + 'ai_ops') -RedirectStandardInput (Join-Path $Root 'sql\seed_base.sql') -NoNewWindow -Wait -PassThru
        if ($p1.ExitCode -eq 0 -and $p2.ExitCode -eq 0 -and $Python) {
            Write-Host '导入补充种子数据 seed_extra.py…'
            & $Python (Join-Path $Root 'scripts\seed_extra.py')
        }
    } else {
        Write-Host '数据库已有业务表，跳过基础种子导入（后端启动时会幂等补齐新增字段与规则）'
    }
    $dumpExe = Join-Path $MysqlHome 'bin\mysqldump.exe'
    if (Test-Path $dumpExe) { $env:MYSQLDUMP_PATH = $dumpExe }
}

Write-Host '=== 2/7 Redis (6379) ==='
if (Test-Port 6379) {
    Write-Host 'Redis 已在运行'
} elseif ($RedisExe) {
    Start-Process -FilePath $RedisExe -ArgumentList '--port', '6379', '--bind', '127.0.0.1', '--save', '""', '--appendonly', 'no' -WindowStyle Hidden | Out-Null
    Start-Sleep -Seconds 2
    if (Test-Port 6379) { Write-Host 'Redis 已启动' } else { Write-Host '[WARN] Redis 启动失败，后端缓存自动降级直查数据库' -ForegroundColor Yellow }
} else {
    Write-Host '[WARN] 未检测到 redis-server，后端缓存自动降级直查数据库（核心功能不受影响）' -ForegroundColor Yellow
}

Write-Host '=== 3/7 Neo4j 知识图谱（neo4j-harness 内嵌 JVM，Bolt 7687，可选）==='
if (Test-Port 7687) {
    Write-Host 'Neo4j 已在运行'
} else {
    $n4jJar = Join-Path $Root '.runtime\neo4j-server\target\neo4j-harness-server-1.0.0.jar'
    $n4jData = Join-Path $Root '.runtime\neo4j\data'
    if ((Test-Path $n4jJar) -and $Java) {
        New-Item -ItemType Directory -Force -Path $n4jData | Out-Null
        Start-Process -FilePath $Java -ArgumentList '-Xms256m', '-Xmx768m', '-jar', "`"$n4jJar`"", "`"$n4jData`"", '7687' -WindowStyle Hidden -RedirectStandardOutput (Join-Path $Logs 'neo4j.out.log') -RedirectStandardError (Join-Path $Logs 'neo4j.err.log') | Out-Null
        for ($i = 0; $i -lt 60; $i++) { if (Test-Port 7687) { break }; Start-Sleep -Seconds 1 }
        if (Test-Port 7687) { Write-Host 'Neo4j 已启动' } else { Write-Host '[WARN] Neo4j 未在 60 秒内就绪，AI 服务自动降级纯向量检索' -ForegroundColor Yellow }
    } else {
        Write-Host '[SKIP] 未找到 neo4j-harness-server jar，图谱增强检索自动降级（不影响问答主链路）' -ForegroundColor Yellow
    }
}

Write-Host '=== 4/7 后端 Spring Boot (8080) ==='
if (Test-Port 8080) {
    Write-Host '后端已在运行'
} else {
    $jar = Join-Path $Root 'backend\target\aiops-backend-1.0.0.jar'
    $needBuild = -not (Test-Path $jar)
    if (-not $needBuild) {
        $latestSrc = (Get-ChildItem (Join-Path $Root 'backend\src') -Recurse -File | Sort-Object LastWriteTime -Descending | Select-Object -First 1).LastWriteTime
        if ($latestSrc -gt (Get-Item $jar).LastWriteTime) { $needBuild = $true; Write-Host '检测到后端源码更新，重新打包…' }
    }
    if ($needBuild) {
        $mvnLocal = Join-Path $Tools 'apache-maven-3.9.9\bin\mvn.cmd'
        $mvn = if (Test-Path $mvnLocal) { $mvnLocal } else { (Get-Command mvn -ErrorAction SilentlyContinue).Source }
        if ($mvn) {
            Push-Location (Join-Path $Root 'backend')
            $mvnArgs = @('-DskipTests', 'package', '-q')
            $settingsXml = Join-Path $Tools 'settings.xml'
            if (Test-Path $settingsXml) { $mvnArgs = @('-s', $settingsXml) + $mvnArgs }
            & $mvn @mvnArgs
            Pop-Location
        }
    }
    if ((Test-Path $jar) -and $Java) {
        Start-Process -FilePath $Java -ArgumentList '-jar', "`"$jar`"" -WorkingDirectory (Join-Path $Root 'backend') -WindowStyle Hidden -RedirectStandardOutput (Join-Path $Logs 'backend.out.log') -RedirectStandardError (Join-Path $Logs 'backend.err.log') | Out-Null
        if (Wait-Http 'http://127.0.0.1:8080/api/system/health' 90 '后端') { Write-Host '后端已启动' }
    } else {
        Write-Host '[ERROR] 后端 jar 不存在或 JDK 不可用，请先执行 Maven 打包并配置 JDK 17' -ForegroundColor Red
    }
}

Write-Host '=== 5/7 本地大模型（自动探测后端：NVIDIA→llama.cpp / 仅 Intel→OpenVINO） ==='
# 确保 .env 存在（自动切换脚本可能重启 AI 服务）
$envPath5 = Join-Path $Root 'ai-service\.env'
if (-not (Test-Path $envPath5)) {
    Copy-Item (Join-Path $Root 'ai-service\.env.example') $envPath5
    Write-Host '[提示] 已从 .env.example 生成 ai-service\.env'
}
$autoBackendScript = Join-Path $Root 'ai-service\llm_finetune\scripts\12_auto_select_backend.ps1'
if (Test-Path $autoBackendScript) {
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $autoBackendScript
    if ($LASTEXITCODE -ne 0) {
        Write-Host '[WARN] 自动后端选择失败，继续按 ai-service\.env 原配置启动（AI 不可用时降级抽取式）' -ForegroundColor Yellow
    }
} else {
    Write-Host '[SKIP] 未找到 12_auto_select_backend.ps1，按原有流程启动' -ForegroundColor Yellow
    if (Test-Port 11434) {
        Write-Host '本地大模型已在运行'
    } else {
        $startLlamaScript = Join-Path $Root 'ai-service\llm_finetune\scripts\05_start_llama_server.ps1'
        if (Test-Path $startLlamaScript) {
            & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $startLlamaScript
            if ($LASTEXITCODE -ne 0) { Write-Host '[WARN] llama-server 启动失败，AI 将按 .env 降级抽取式生成' -ForegroundColor Yellow }
        } else {
            $llamaExe = Join-Path $Root '.runtime\llm\llama-cuda\llama-server.exe'
            if (-not (Test-Path $llamaExe)) { $llamaExe = Join-Path $Root '.runtime\llm\llama-cpu\llama-server.exe' }
            $llamaModel = Join-Path $Root '.runtime\llm\models\qwen2.5-3b-instruct-q4_k_m.gguf'
            if ((Test-Path $llamaExe) -and (Test-Path $llamaModel)) {
                $llamaArgs = @('-m', "`"$llamaModel`"", '--host', '127.0.0.1', '--port', '11434', '-c', '4096', '-t', '8', '--no-warmup')
                if ($llamaExe -match 'llama-cuda') { $llamaArgs += @('-ngl', '99') }
                Start-Process -FilePath $llamaExe -ArgumentList $llamaArgs -WindowStyle Hidden -RedirectStandardOutput (Join-Path $Logs 'llama-server.out.log') -RedirectStandardError (Join-Path $Logs 'llama-server.err.log') | Out-Null
                if (Wait-Http 'http://127.0.0.1:11434/health' 120 'llama-server') { Write-Host '本地大模型已启动' }
            } else {
                Write-Host '[SKIP] 未找到本地 llama-server，AI 生成按 ai-service\.env 的 LLM 配置执行（未配置 Key 则走抽取式）' -ForegroundColor Yellow
            }
        }
    }
}

Write-Host '=== 6/7 AI 服务 FastAPI (8000) ==='
if (Test-Port 8000) {
    Write-Host 'AI 服务已在运行'
} else {
    $env:HF_ENDPOINT = 'https://hf-mirror.com'
    $m3eCache = Join-Path $env:USERPROFILE '.cache\huggingface\hub\models--moka-ai--m3e-base\snapshots'
    $whisperCache = Join-Path $Root 'ai-service\models\whisper\models--Systran--faster-whisper-base\snapshots'
    # 仅当 Embedding 与 ASR 模型均已缓存时才开启离线模式；否则允许通过 hf-mirror 拉取缺失模型
    if ((Test-Path $m3eCache) -and (Test-Path $whisperCache)) {
        $env:HF_HUB_OFFLINE = '1'
    } else {
        $env:HF_HUB_OFFLINE = '0'
    }
    $envPath = Join-Path $Root 'ai-service\.env'
    if (-not (Test-Path $envPath)) {
        Copy-Item (Join-Path $Root 'ai-service\.env.example') $envPath
        Write-Host '[提示] 已从 .env.example 生成 ai-service\.env，未配置 LLM_API_KEY 时使用本地抽取式生成'
    }
    $aiDir = Join-Path $Root 'ai-service'
    Start-Process -FilePath $Python -ArgumentList '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8000' -WorkingDirectory $aiDir -WindowStyle Hidden -RedirectStandardOutput (Join-Path $Logs 'ai.out.log') -RedirectStandardError (Join-Path $Logs 'ai.err.log') | Out-Null
    Write-Host 'AI 服务启动中（首次加载 Embedding 模型或构建向量索引约需 15~60 秒）…'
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
    $npmCmd = (Get-Command npm.cmd -ErrorAction SilentlyContinue).Source
    if (-not $npmCmd) { $npmCmd = (Get-Command npm -ErrorAction SilentlyContinue).Source }
    Start-Process -FilePath $npmCmd -ArgumentList 'run', 'dev', '--', '--host', '127.0.0.1', '--port', '5173' -WorkingDirectory $feDir -WindowStyle Hidden -RedirectStandardOutput (Join-Path $Logs 'frontend.out.log') -RedirectStandardError (Join-Path $Logs 'frontend.err.log') | Out-Null
    if (Wait-Http 'http://127.0.0.1:5173/' 60 '前端') { Write-Host '前端已启动' }
}

Write-Host ''
Write-Host '================ 访问入口 ================'
Write-Host ' 管理后台   : http://127.0.0.1:5173    （账号 admin / 123456）'
Write-Host ' 后端接口   : http://127.0.0.1:8080/api/system/health'
Write-Host ' AI 服务    : http://127.0.0.1:8000/health'
Write-Host ' 知识图谱   : bolt://127.0.0.1:7687（可选 Neo4j harness，未启动时自动降级）'
Write-Host ' 微信小程序 : 微信开发者工具导入 miniprogram 目录（勾选「不校验合法域名」）'
Write-Host '========================================='
try {
    $h = Invoke-RestMethod 'http://127.0.0.1:8080/api/system/health' -TimeoutSec 5
    Write-Host ("健康检查: " + ($h.data | ConvertTo-Json -Compress))
} catch { }

