const { post } = require('../../utils/request')

Page({
  data: {
    username: 'operator',
    password: '123456',
    loading: false,
    accounts: [
      { username: 'operator', label: '操作工 张伟' },
      { username: 'engineer', label: '工程师 王强' },
      { username: 'dispatcher', label: '调度员 李建国' },
      { username: 'admin', label: '管理员' }
    ]
  },
  onInput(e) {
    const field = e.currentTarget.dataset.field
    this.setData({ [field]: e.detail.value })
  },
  fill(e) {
    this.setData({ username: e.currentTarget.dataset.username, password: '123456' })
  },
  async login() {
    const { username, password } = this.data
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