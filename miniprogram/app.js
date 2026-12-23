App({
  globalData: {
    baseUrl: 'http://127.0.0.1:8080/api',
    user: null
  },
  onLaunch() {
    const user = wx.getStorageSync('aiops_user')
    if (user) this.globalData.user = user
  }
})