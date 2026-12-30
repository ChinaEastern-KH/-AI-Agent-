const { getBaseUrl } = require('./config')

App({
  globalData: {
    baseUrl: getBaseUrl(),
    user: null
  },
  onLaunch() {
    this.globalData.baseUrl = getBaseUrl()
    const user = wx.getStorageSync('aiops_user')
    if (user) this.globalData.user = user
  }
})
