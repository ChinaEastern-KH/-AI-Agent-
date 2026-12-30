const { get } = require('../../utils/request')
const { STATUS_TAG, hasRole } = require('../../utils/dict')

Page({
  data: {
    tabs: ['全部', '待派单', '待接单', '维修中', '待验收', '已归档', '已取消'],
    status: '全部',
    isEngineer: false,
    mineOnly: false,
    list: [],
    page: 1,
    size: 10,
    total: 0,
    loading: false,
    loaded: false
  },

  onLoad() {
    const user = wx.getStorageSync('aiops_user') || {}
    const isEngineer = hasRole(user, 'ENGINEER')
    let status = '全部'
    let mineOnly = false
    if (isEngineer) {
      status = '待接单'
      mineOnly = true
    }
    this.setData({ isEngineer, status, mineOnly })
  },

  onShow() {
    if (!wx.getStorageSync('aiops_token')) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    this.load(true)
  },

  onPullDownRefresh() {
    this.load(true).finally(() => wx.stopPullDownRefresh())
  },

  onReachBottom() {
    if (this.data.list.length < this.data.total) this.load(false)
  },

  switchTab(e) {
    this.setData({ status: e.currentTarget.dataset.status })
    this.load(true)
  },

  toggleMine(e) {
    this.setData({ mineOnly: e.detail.value })
    this.load(true)
  },

  async load(reset) {
    if (this.data.loading) return
    this.setData({ loading: true })
    const page = reset ? 1 : this.data.page + 1
    const query = { page, size: this.data.size }
    if (this.data.status !== '全部') query.status = this.data.status
    if (this.data.isEngineer && this.data.mineOnly) query.scope = 'assigned'
    try {
      const res = await get('/work-orders', query)
      const records = (res.records || []).map((o) => Object.assign({}, o, { tagClass: STATUS_TAG[o.status] || 'tag-gray' }))
      this.setData({
        list: reset ? records : this.data.list.concat(records),
        page,
        total: res.total || 0
      })
    } catch (e) { /* ignore */ }
    this.setData({ loading: false, loaded: true })
  },

  goDetail(e) {
    wx.navigateTo({ url: '/pages/order-detail/order-detail?id=' + e.currentTarget.dataset.id })
  },

  goReport() {
    wx.navigateTo({ url: '/pages/report/report' })
  }
})