const { get } = require('../../utils/request')

const STATUS_TAG = { '正常': 'tag-green', '维修中': 'tag-orange', '停用': 'tag-gray', '报废': 'tag-red' }

Page({
  data: {
    keyword: '',
    list: [],
    page: 1,
    size: 20,
    total: 0,
    loading: false
  },

  onLoad() {
    this.load(true)
  },

  onPullDownRefresh() {
    this.load(true).finally(() => wx.stopPullDownRefresh())
  },

  onReachBottom() {
    if (this.data.list.length < this.data.total) this.load(false)
  },

  onInput(e) {
    this.setData({ keyword: e.detail.value })
  },

  search() {
    this.load(true)
  },

  async load(reset) {
    if (this.data.loading) return
    this.setData({ loading: true })
    const page = reset ? 1 : this.data.page + 1
    try {
      const params = { page, size: this.data.size }
      const keyword = (this.data.keyword || '').trim()
      if (keyword) params.keyword = keyword
      const res = await get('/devices', params)
      const records = (res.records || []).map((d) => Object.assign({}, d, { tagClass: STATUS_TAG[d.status] || 'tag-gray' }))
      this.setData({
        list: reset ? records : this.data.list.concat(records),
        page,
        total: res.total || 0
      })
    } catch (e) { /* ignore */ }
    this.setData({ loading: false })
  },

  goReport(e) {
    wx.navigateTo({ url: '/pages/report/report?deviceId=' + e.currentTarget.dataset.id })
  }
})