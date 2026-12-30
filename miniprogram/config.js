// 小程序运行环境配置（后端地址的唯一入口）
// 优先级：运行期本地存储覆盖 aiops_base_url > config.local.js > 默认地址（开发者工具模拟器本机）
// 真机联调：在仓库根目录执行  powershell -ExecutionPolicy Bypass -File scripts\set-miniprogram-host.ps1
//           脚本会自动探测电脑局域网 IP 并写入 config.local.js，无需改动业务代码
const DEFAULT_BASE_URL = 'http://127.0.0.1:8080/api'
const STORAGE_KEY = 'aiops_base_url'

let localConfig = {}
try {
  localConfig = require('./config.local.js') || {}
} catch (e) {
  localConfig = {}
}

function normalize(url) {
  return String(url || '').trim().replace(/\/+$/, '')
}

function getBaseUrl() {
  try {
    const saved = normalize(wx.getStorageSync(STORAGE_KEY))
    if (saved) return saved
  } catch (e) { /* ignore */ }
  const local = normalize(localConfig.baseUrl)
  if (local) return local
  return DEFAULT_BASE_URL
}

// 运行期临时覆盖（setBaseUrl('') 清除覆盖），供调试或切换环境使用；不提供界面入口
function setBaseUrl(url) {
  const v = normalize(url)
  try {
    if (v) wx.setStorageSync(STORAGE_KEY, v)
    else wx.removeStorageSync(STORAGE_KEY)
  } catch (e) { /* ignore */ }
  return getBaseUrl()
}

module.exports = { getBaseUrl, setBaseUrl, DEFAULT_BASE_URL, STORAGE_KEY }
