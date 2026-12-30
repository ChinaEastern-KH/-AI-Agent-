# ============================================================
# 设置微信小程序真机联调的后端地址（局域网 IP / 环境变量化）
# 原理：小程序业务代码只从 miniprogram\config.js 读取后端地址；
#       本脚本把探测到的电脑局域网 IP 写入 miniprogram\config.local.js（覆盖默认 127.0.0.1），
#       无需改动 request.js 等业务代码；仓库中 config.local.js 默认留空，模拟器走 127.0.0.1。
# 用法：
#   powershell -ExecutionPolicy Bypass -File scripts\set-miniprogram-host.ps1                 # 自动探测局域网 IP 并写入
#   powershell -ExecutionPolicy Bypass -File scripts\set-miniprogram-host.ps1 -HostIp 192.168.1.20 -Port 8080
#   powershell -ExecutionPolicy Bypass -File scripts\set-miniprogram-host.ps1 -Reset           # 恢复默认（留空 → 127.0.0.1）
#   powershell -ExecutionPolicy Bypass -File scripts\set-miniprogram-host.ps1 -AppId wx1234567890abcdef   # 同时写入真实 AppID
#   powershell -ExecutionPolicy Bypass -File scripts\set-miniprogram-host.ps1 -AddFirewallRule  # 添加入站 8080 防火墙规则（需管理员）
# ============================================================
param(
    [string]$HostIp = '',
    [int]$Port = 8080,
    [string]$AppId = '',
    [switch]$Reset,
    [switch]$AddFirewallRule
)
$ErrorActionPreference = 'Stop'
$Repo = Split-Path -Parent $PSScriptRoot
$MpDir = Join-Path $Repo 'miniprogram'
$localFile = Join-Path $MpDir 'config.local.js'
$projectConfig = Join-Path $MpDir 'project.config.json'
if (-not (Test-Path $MpDir)) { Write-Host "[ERROR] 未找到小程序目录：$MpDir" -ForegroundColor Red; exit 1 }

function Write-Utf8NoBom([string]$path, [string]$text) {
    [IO.File]::WriteAllText($path, $text, (New-Object Text.UTF8Encoding($false)))
}

function Get-LanIp {
    # 1) 优先取默认路由所在网卡的 IPv4（真实出口网卡，避免选中 WSL/虚拟网卡）
    try {
        $routes = Get-NetRoute -AddressFamily IPv4 -DestinationPrefix '0.0.0.0/0' -ErrorAction Stop |
            Sort-Object RouteMetric, InterfaceMetric
        foreach ($r in $routes) {
            $ips = Get-NetIPAddress -InterfaceIndex $r.InterfaceIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue |
                Where-Object { $_.IPAddress -notmatch '^127\.' -and $_.IPAddress -notmatch '^169\.254\.' }
            $pick = ($ips | Where-Object { $_.PrefixOrigin -in @('Dhcp', 'Manual') } | Select-Object -First 1)
            if (-not $pick) { $pick = ($ips | Select-Object -First 1) }
            if ($pick) { return $pick.IPAddress }
        }
    } catch { }
    # 2) 回退：本机主机名解析
    $addrs = [System.Net.Dns]::GetHostAddresses([System.Net.Dns]::GetHostName()) |
        Where-Object { $_.AddressFamily -eq 'InterNetwork' -and $_.IPAddressToString -notmatch '^(127\.|169\.254\.)' }
    if ($addrs) { return ($addrs | Select-Object -First 1).IPAddressToString }
    return ''
}

if ($Reset) {
    $content = @"
// 真机联调地址覆盖文件：由 scripts\set-miniprogram-host.ps1 自动写入（留空则使用 config.js 默认值）
// 仓库默认留空（模拟器走 http://127.0.0.1:8080/api）；真机联调时重新运行脚本即可更新为电脑局域网 IP
module.exports = { baseUrl: '' }
"@
    Write-Utf8NoBom $localFile $content
    Write-Host "[OK] 已恢复默认地址（127.0.0.1:8080，开发者工具模拟器使用）" -ForegroundColor Green
    exit 0
}

if (-not $HostIp) { $HostIp = Get-LanIp }
if (-not $HostIp) {
    Write-Host '[ERROR] 未探测到局域网 IPv4 地址，请手动指定：-HostIp 192.168.x.x' -ForegroundColor Red
    exit 1
}
if ($HostIp -notmatch '^(\d{1,3}\.){3}\d{1,3}$') {
    Write-Host "[ERROR] -HostIp 不是合法 IPv4 地址：$HostIp" -ForegroundColor Red
    exit 1
}
$baseUrl = "http://${HostIp}:${Port}/api"
$content = @"
// 真机联调地址覆盖文件：由 scripts\set-miniprogram-host.ps1 自动写入（留空则使用 config.js 默认值）
// 当前地址：$baseUrl （生成时间：$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')）
// 真机需与电脑处于同一局域网；重新运行脚本可更新，-Reset 可恢复默认
module.exports = { baseUrl: '$baseUrl' }
"@
Write-Utf8NoBom $localFile $content
Write-Host "[OK] 已写入 $localFile" -ForegroundColor Green
Write-Host "     后端地址：$baseUrl"

# 可选：写入真实 AppID（游客 AppID 无法真机预览/扫码）
if ($AppId) {
    if ($AppId -eq 'touristappid') {
        Write-Host '[WARN] -AppId 仍为 touristappid，真机预览/扫码不可用' -ForegroundColor Yellow
    }
    $raw = [IO.File]::ReadAllText($projectConfig, [Text.Encoding]::UTF8)
    if ($raw -match '"appid"\s*:\s*"[^"]*"') {
        $raw = [regex]::Replace($raw, '"appid"\s*:\s*"[^"]*"', ('"appid": "' + $AppId + '"'))
        Write-Utf8NoBom $projectConfig $raw
        Write-Host "[OK] 已写入 project.config.json appid=$AppId" -ForegroundColor Green
    } else {
        Write-Host '[WARN] project.config.json 中未找到 appid 字段，请手动填写' -ForegroundColor Yellow
    }
} else {
    try {
        $cur = ([IO.File]::ReadAllText($projectConfig, [Text.Encoding]::UTF8) | ConvertFrom-Json).appid
        if (-not $cur -or $cur -eq 'touristappid') {
            Write-Host '[提示] 当前 project.config.json appid 为 touristappid：真机预览/扫码/录音需换成真实 AppID（可加 -AppId wx... 写入）' -ForegroundColor Yellow
        }
    } catch { }
}

# 检查后端监听与网络可达性
$listen = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if (-not $listen) {
    Write-Host "[WARN] 端口 $Port 当前未监听：请先启动后端（scripts\start-all.ps1 或运行后端 jar）" -ForegroundColor Yellow
} else {
    $loopOnly = $true
    foreach ($l in $listen) {
        if ($l.LocalAddress -notin @('127.0.0.1', '::1')) { $loopOnly = $false }
    }
    if ($loopOnly) {
        Write-Host "[WARN] 后端只监听回环地址 127.0.0.1，真机无法访问；请确认 Spring Boot 未设置 server.address=127.0.0.1" -ForegroundColor Yellow
    } else {
        Write-Host "[OK] 后端端口 $Port 已监听（$((($listen | ForEach-Object { $_.LocalAddress }) | Sort-Object -Unique) -join ', ')）" -ForegroundColor Green
    }
}

if ($AddFirewallRule) {
    try {
        $exist = Get-NetFirewallRule -DisplayName 'AIOps Backend 8080' -ErrorAction SilentlyContinue
        if (-not $exist) {
            New-NetFirewallRule -DisplayName 'AIOps Backend 8080' -Direction Inbound -Action Allow -Protocol TCP -LocalPort $Port -Profile Private, Domain -ErrorAction Stop | Out-Null
            Write-Host "[OK] 已添加入站防火墙规则：AIOps Backend $Port（专用/域网络）" -ForegroundColor Green
        } else {
            Write-Host "[OK] 防火墙规则已存在：AIOps Backend 8080" -ForegroundColor DarkGray
        }
    } catch {
        Write-Host "[WARN] 添加防火墙规则失败（需要管理员终端）：$($_.Exception.Message)" -ForegroundColor Yellow
        Write-Host "       可手动以管理员身份执行：New-NetFirewallRule -DisplayName 'AIOps Backend 8080' -Direction Inbound -Action Allow -Protocol TCP -LocalPort $Port -Profile Private,Domain" -ForegroundColor DarkGray
    }
} else {
    Write-Host "[提示] 若真机无法连接，请确认 Windows 防火墙允许 $Port 入站（可加 -AddFirewallRule 由管理员终端自动添加）" -ForegroundColor DarkGray
}

Write-Host ''
Write-Host '下一步（真机联调）：'
Write-Host "  1. 手机与电脑连接同一 Wi-Fi，手机浏览器访问 http://${HostIp}:${Port}/api/system/health 应返回 JSON"
Write-Host '  2. 微信开发者工具打开 miniprogram 目录：详情 → 本地设置 → 勾选「不校验合法域名、web-view（业务域名）、TLS 版本以及 HTTPS 证书」'
Write-Host '  3. 使用「预览」或「真机调试」扫码（需已配置真实 AppID 并登录有权限的微信号）'
Write-Host '  4. 恢复模拟器默认地址：scripts\set-miniprogram-host.ps1 -Reset'
