const { roleText } = require('../../utils/dict')

Page({
  data: {
    user: null,
    roleName: '',
    avatar: 'U'
  },

  onShow() {
    if (!wx.getStorageSync('aiops_token')) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    const user = wx.getStorageSync('aiops_user') || {}
    this.setData({
      user,
      roleName: roleText(user.roles),
      avatar: (user.realName || 'U').slice(0, 1)
    })
  },

  logout() {
    wx.showModal({
      title: '退出登录',
      content: '确认退出当前账号？',
      success: (res) => {
        if (!res.confirm) return
        wx.removeStorageSync('aiops_token')
        wx.removeStorageSync('aiops_user')
        getApp().globalData.user = null
        wx.reLaunch({ url: '/pages/login/login' })
      }
    })
  }
})
