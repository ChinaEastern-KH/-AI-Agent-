const BASE_URL = 'http://127.0.0.1:8080/api'

function getToken() {
  return wx.getStorageSync('aiops_token') || ''
}

function toLogin() {
  wx.removeStorageSync('aiops_token')
  wx.removeStorageSync('aiops_user')
  wx.reLaunch({ url: '/pages/login/login' })
}

function request(options) {
  return new Promise((resolve, reject) => {
    const token = getToken()
    wx.request({
      url: BASE_URL + options.url,
      method: options.method || 'GET',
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
        wx.showToast({ title: '网络异常，请检查后端服务是否启动', icon: 'none' })
        reject(err)
      }
    })
  })
}

function uploadImage(filePath) {
  return new Promise((resolve, reject) => {
    const token = getToken()
    wx.uploadFile({
      url: BASE_URL + '/files/upload',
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
      fail: reject
    })
  })
}

const get = (url, data) => request({ url, data, method: 'GET' })
const post = (url, data, extra) => request(Object.assign({ url, data, method: 'POST' }, extra || {}))

module.exports = { BASE_URL, request, get, post, uploadImage, getToken, toLogin }