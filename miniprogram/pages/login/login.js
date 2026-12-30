const { post } = require('../../utils/request')

Page({
  data: {
    username: '',
    password: '',
    loading: false
  },
  onInput(e) {
    const field = e.currentTarget.dataset.field
    this.setData({ [field]: e.detail.value })
  },
  async login() {
    const username = (this.data.username || '').trim()
    const password = this.data.password || ''
    if (!username || !password) {
      wx.showToast({ title: '请输入用户名和密码', icon: 'none' })
      return
    }
    this.setData({ loading: true })
    try {
      const data = await post('/auth/login', { username, password })
      wx.setStorageSync('aiops_token', data.token)
      wx.setStorageSync('aiops_user', data.user)
      getApp().globalData.user = data.user
      wx.showToast({ title: '登录成功', icon: 'success' })
      setTimeout(() => wx.switchTab({ url: '/pages/home/home' }), 400)
    } catch (e) {
      // toast already shown
    } finally {
      this.setData({ loading: false })
    }
  }
})
