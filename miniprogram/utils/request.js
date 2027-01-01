const { getBaseUrl } = require('../config')

// 每次请求实时读取：支持 config.local.js（局域网 IP）与运行期 storage 覆盖

function getToken() {
  return wx.getStorageSync('aiops_token') || ''
}

function toLogin() {
  wx.removeStorageSync('aiops_token')
  wx.removeStorageSync('aiops_user')
  wx.reLaunch({ url: '/pages/login/login' })
}

function request(options) {
  const method = (options.method || 'GET').toUpperCase()
  // 弱网适配：GET 请求失败时自动重试一次；POST/PUT/DELETE 不重试，避免重复提交工单
  const maxRetries = options.retries != null ? options.retries : (method === 'GET' ? 1 : 0)
  let attempt = 0
  return new Promise((resolve, reject) => {
    const send = () => {
      const token = getToken()
      wx.request({
        url: getBaseUrl() + options.url,
        method,
        data: options.data || {},
        timeout: options.timeout || 90000,
        header: Object.assign(
          { 'Content-Type': 'application/json' },
          token ? { Authorization: 'Bearer ' + token } : {}
        ),
        success(res) {
          const body = res.data
          if (res.statusCode === 200 && body && body.code === 200) {
            resolve(body.data)
            return
          }
          if (body && body.code === 401) {
            wx.showToast({ title: '登录已过期，请重新登录', icon: 'none' })
            toLogin()
            reject(body)
            return
          }
          wx.showToast({ title: (body && body.message) || '请求失败', icon: 'none' })
          reject(body || res)
        },
        fail(err) {
          if (attempt < maxRetries) {
            attempt += 1
            setTimeout(send, 500 * attempt)
            return
          }
          wx.showToast({ title: '网络不稳定，请检查局域网连接', icon: 'none' })
          reject(err)
        }
      })
    }
    send()
  })
}

function uploadImage(filePath) {
  return new Promise((resolve, reject) => {
    const token = getToken()
    wx.uploadFile({
      url: getBaseUrl() + '/files/upload',
      filePath,
      name: 'file',
      header: token ? { Authorization: 'Bearer ' + token } : {},
      success(res) {
        try {
          const body = JSON.parse(res.data)
          if (body.code === 200) {
            resolve(body.data)
          } else {
            wx.showToast({ title: body.message || '上传失败', icon: 'none' })
            reject(body)
          }
        } catch (e) {
          reject(e)
        }
      },
      fail(err) {
        wx.showToast({ title: '图片上传失败，请检查网络', icon: 'none' })
        reject(err)
      }
    })
  })
}

// 语音上报：上传音频到后端 /api/ai/asr（faster-whisper 转写），返回 { text, audioSeconds, durationMs, engine }
function uploadAudio(filePath, extra = {}) {
  return new Promise((resolve, reject) => {
    const token = getToken()
    wx.uploadFile({
      url: getBaseUrl() + '/ai/asr',
      filePath,
      name: 'file',
      timeout: 120000,
      header: token ? { Authorization: 'Bearer ' + token } : {},
      success(res) {
        try {
          const body = JSON.parse(res.data)
          if (body.code === 200) {
            resolve(body.data)
          } else {
            wx.showToast({ title: body.message || '语音识别失败', icon: 'none' })
            reject(body)
          }
        } catch (e) {
          reject(e)
        }
      },
      fail(err) {
        wx.showToast({ title: '语音上传失败，请检查网络', icon: 'none' })
        reject(err)
      }
    })
  })
}

const get = (url, data) => request({ url, data, method: 'GET' })
const post = (url, data, extra) => request(Object.assign({ url, data, method: 'POST' }, extra || {}))

// 纯 JS UTF-8 增量解码（兼容不支持 TextDecoder 的小程序基础库版本，支持跨 chunk 多字节字符）
function createUtf8Decoder() {
  let pending = []
  return {
    push(arrayBuffer) {
      const bytes = new Uint8Array(arrayBuffer)
      const all = pending.concat(Array.from(bytes))
      let str = ''
      let i = 0
      while (i < all.length) {
        const b0 = all[i]
        let need = 0
        let code = 0
        if (b0 < 0x80) { need = 1; code = b0 }
        else if ((b0 & 0xe0) === 0xc0) { need = 2; code = b0 & 0x1f }
        else if ((b0 & 0xf0) === 0xe0) { need = 3; code = b0 & 0x0f }
        else if ((b0 & 0xf8) === 0xf0) { need = 4; code = b0 & 0x07 }
        else { i += 1; continue }
        if (i + need > all.length) break
        let ok = true
        for (let k = 1; k < need; k++) {
          const bk = all[i + k]
          if ((bk & 0xc0) !== 0x80) { ok = false; break }
          code = (code << 6) | (bk & 0x3f)
        }
        if (!ok) { i += 1; continue }
        if (code > 0xffff) {
          code -= 0x10000
          str += String.fromCharCode(0xd800 + (code >> 10), 0xdc00 + (code & 0x3ff))
        } else {
          str += String.fromCharCode(code)
        }
        i += need
      }
      pending = all.slice(i)
      return str
    }
  }
}

// SSE 流式 POST（微信 wx.request enableChunked 分块接收），返回 Promise（done/saved 后 resolve）
function postStream(url, data, onEvent, extra = {}) {
  return new Promise((resolve, reject) => {
    const decoder = createUtf8Decoder()
    let buffer = ''
    let finished = false
    let gotAny = false
    const task = wx.request({
      url: getBaseUrl() + url,
      method: 'POST',
      data: data || {},
      timeout: extra.timeout || 240000,
      enableChunked: true,
      responseType: 'text',
      header: Object.assign(
        { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
        getToken() ? { Authorization: 'Bearer ' + getToken() } : {}
      ),
      success(res) {
        // 若服务端返回普通 JSON（如鉴权失败或降级响应），走非流式逻辑
        const body = res.data
        if (typeof body === 'string' && body.trim().startsWith('{')) {
          try {
            const j = JSON.parse(body)
            if (j && j.code && j.code !== 200) {
              reject(j)
              return
            }
          } catch (e) { /* ignore */ }
        }
        flush(true)
        if (!finished) resolve({ streamEnded: true })
      },
      fail(err) {
        reject(err)
      }
    })
    const handleBlock = (block) => {
      const lines = block.split(/\r?\n/).filter((l) => l.indexOf('data:') === 0)
      if (!lines.length) return
      const raw = lines.map((l) => l.slice(5).replace(/^ /, '')).join('\n')
      let ev
      try {
        ev = JSON.parse(raw)
      } catch (e) { return }
      gotAny = true
      if (ev.type === 'saved' && !finished) {
        finished = true
        if (onEvent) onEvent(ev)
        // 收到 saved 即代表服务端已完成落库与全部事件，立即结束等待，避免服务端慢关闭连接时界面一直停留在思考中
        resolve({ streamEnded: true })
        return
      }
      if (onEvent) onEvent(ev)
    }
    const flush = (isEnd) => {
      buffer = buffer.replace(/\r\n/g, '\n')
      let idx
      while ((idx = buffer.indexOf('\n\n')) >= 0) {
        const block = buffer.slice(0, idx)
        buffer = buffer.slice(idx + 2)
        handleBlock(block)
      }
      if (isEnd && buffer.trim()) {
        handleBlock(buffer)
        buffer = ''
      }
    }
    if (task && task.onChunkReceived) {
      task.onChunkReceived((res) => {
        if (!res || !res.data) return
        const text = decoder.push(res.data)
        buffer += text
        flush(false)
      })
    }
  })
}

module.exports = { getBaseUrl, request, get, post, postStream, uploadImage, uploadAudio, getToken, toLogin }