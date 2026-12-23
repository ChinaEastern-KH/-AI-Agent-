const { get } = require('../../utils/request')
const { roleText, STATUS_TAG } = require('../../utils/dict')

Page({
  data: {
    user: null,
    roleName: '',
    summary: { deviceTotal: '-', orderActive: '-', deviceRepairing: '-' },
    todoTitle: '待我处理',
    todoList: [],
    loading: false
  },

  onShow() {
    const token = wx.getStorageSync('aiops_token')
    const user = wx.getStorageSync('aiops_user')
    if (!token || !user) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    this.setData({ user, roleName: roleText(user.roles) })
    this.loadData(user)
  },

  onPullDownRefresh() {
    const user = wx.getStorageSync('aiops_user')
    if (user) this.loadData(user).finally(() => wx.stopPullDownRefresh())
  },

  async loadData(user) {
    this.setData({ loading: true })
    try {
      const summary = await get('/dashboard/summary')
      this.setData({
        summary: {
          deviceTotal: summary.deviceTotal,
          orderActive: summary.orderActive,
          deviceRepairing: summary.deviceRepairing
        }
      })
    } catch (e) { /* ignore */ }

    const roles = user.roles || []
    let query = { page: 1, size: 5 }
    if (roles.indexOf('ENGINEER') >= 0) {
      query.scope = 'assigned'
      query.status = '待接单,维修中'
      this.setData({ todoTitle: '指派给我的工单' })
    } else if (roles.indexOf('ADMIN') >= 0 || roles.indexOf('DISPATCHER') >= 0) {
      query.status = '待派单'
      this.setData({ todoTitle: '待派单的工单' })
    } else {
      query.scope = 'reported'
      query.status = '待派单,待接单,维修中,待验收'
      this.setData({ todoTitle: '我上报的工单' })
    }
    try {
      const res = await get('/work-orders', query)
      const list = (res.records || []).map((o) => Object.assign({}, o, { tagClass: STATUS_TAG[o.status] || 'tag-gray' }))
      this.setData({ todoList: list })
    } catch (e) { /* ignore */ }
    this.setData({ loading: false })
  },

  goReport() {
    wx.navigateTo({ url: '/pages/report/report' })
  },

  goDevices() {
    wx.navigateTo({ url: '/pages/devices/devices' })
  },

  goOrders() {
    wx.switchTab({ url: '/pages/orders/orders' })
  },

  goAi() {
    wx.switchTab({ url: '/pages/ai/ai' })
  },

  goDetail(e) {
    wx.navigateTo({ url: '/pages/order-detail/order-detail?id=' + e.currentTarget.dataset.id })
  },

  scanReport() {
    wx.scanCode({
      onlyFromCamera: false,
      success: async (res) => {
        const code = (res.result || '').trim()
        try {
          const page = await get('/devices', { keyword: code, page: 1, size: 1 })
          const hit = (page.records || [])[0]
          if (hit) {
            wx.navigateTo({ url: '/pages/report/report?deviceId=' + hit.id })
          } else {
            wx.showToast({ title: '未匹配到设备：' + code, icon: 'none' })
          }
        } catch (e) { /* ignore */ }
      },
      fail: () => {}
    })
  }
})