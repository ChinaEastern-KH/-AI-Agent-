const { get, post } = require('../../utils/request')
const { STATUS_TAG, ACTION_LABELS, hasRole } = require('../../utils/dict')

Page({
  data: {
    id: null,
    order: null,
    detail: null,
    opsCase: null,
    user: null,
    tagClass: 'tag-gray',
    logs: [],
    canAccept: false,
    canComplete: false,
    canArchive: false,
    canCancel: false,
    canRate: false,
    canAssign: false,
    showAssign: false,
    assignCandidates: [],
    assignStrategy: '',
    assignLoading: false,
    showRate: false,
    rateScore: 5,
    rateComment: '',
    showComplete: false,
    repairResult: '',
    repairHours: '1',
    spareParts: [],
    submitting: false
  },

  onLoad(options) {
    this.setData({ id: options.id, user: wx.getStorageSync('aiops_user') || {} })
  },

  onShow() {
    if (!wx.getStorageSync('aiops_token')) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    if (this.data.id) this.load()
  },

  onPullDownRefresh() {
    this.load().finally(() => wx.stopPullDownRefresh())
  },

  async load() {
    try {
      const detail = await get('/work-orders/' + this.data.id)
      const user = this.data.user
      const isAdmin = hasRole(user, 'ADMIN')
      const isDispatcher = hasRole(user, 'DISPATCHER')
      const isAssignee = detail.assigneeId && user.id === detail.assigneeId
      const logs = (detail.logs || []).map((l) => Object.assign({}, l, { actionLabel: ACTION_LABELS[l.action] || l.action }))
      let opsCase = null
      if (detail.status === '已归档' && (isAdmin || isDispatcher || hasRole(user, 'ENGINEER'))) {
        try {
          opsCase = await get('/ops-cases/by-order/' + this.data.id)
        } catch (e) { opsCase = null }
      }
      this.setData({
        detail,
        opsCase,
        tagClass: STATUS_TAG[detail.status] || 'tag-gray',
        logs,
        canAccept: detail.status === '待接单' && (isAdmin || isAssignee),
        canAssign: detail.status === '待派单' && (isAdmin || isDispatcher),
        canComplete: detail.status === '维修中' && (isAdmin || isAssignee),
        canArchive: detail.status === '待验收' && (isAdmin || isDispatcher),
        canCancel: ['待派单', '待接单'].indexOf(detail.status) >= 0 && (isAdmin || isDispatcher),
        canRate: detail.status === '已归档' && !detail.satisfactionScore && (isAdmin || (user.id && user.id === detail.reporterId))
      })
    } catch (e) { /* ignore */ }
  },

  // ---- 接单 ----
  accept() {
    wx.showModal({
      title: '接单确认',
      content: '确认接单并开始维修？接单后设备状态同步置为维修中。',
      success: async (res) => {
        if (!res.confirm) return
        try {
          await post(`/work-orders/${this.data.id}/accept`, {})
          wx.showToast({ title: '接单成功', icon: 'success' })
          this.load()
        } catch (e) { /* ignore */ }
      }
    })
  },

  // ---- 完成维修 ----
  async openComplete() {
    this.setData({ showComplete: true, repairResult: '', repairHours: '1' })
    try {
      const list = await get('/spare-parts')
      this.setData({
        spareParts: list.map((p) => ({ id: p.id, name: p.name, unit: p.unit, stock: p.stock, qty: 0 }))
      })
    } catch (e) { /* ignore */ }
  },

  noop() {},

  closeComplete() {
    this.setData({ showComplete: false })
  },

  onRepairInput(e) {
    this.setData({ repairResult: e.detail.value })
  },

  onHoursInput(e) {
    this.setData({ repairHours: e.detail.value })
  },

  minusPart(e) {
    const idx = e.currentTarget.dataset.idx
    const parts = this.data.spareParts
    if (parts[idx].qty > 0) parts[idx].qty -= 1
    this.setData({ spareParts: parts })
  },

  plusPart(e) {
    const idx = e.currentTarget.dataset.idx
    const parts = this.data.spareParts
    if (parts[idx].qty < parts[idx].stock) parts[idx].qty += 1
    else wx.showToast({ title: '不能超过库存', icon: 'none' })
    this.setData({ spareParts: parts })
  },

  async submitComplete() {
    const { repairResult, repairHours, spareParts, submitting } = this.data
    if (submitting) return
    if (!repairResult.trim()) { wx.showToast({ title: '请填写维修过程与结果', icon: 'none' }); return }
    const parts = spareParts.filter((p) => p.qty > 0).map((p) => ({ partId: p.id, quantity: p.qty }))
    this.setData({ submitting: true })
    try {
      await post(`/work-orders/${this.data.id}/complete`, {
        repairResult: repairResult.trim(),
        repairHours: Number(repairHours) || 0,
        parts
      })
      wx.showToast({ title: '已提交验收', icon: 'success' })
      this.setData({ showComplete: false })
      this.load()
    } catch (e) { /* ignore */ } finally {
      this.setData({ submitting: false })
    }
  },

  // ---- 归档 ----
  archive() {
    wx.showModal({
      title: '验收归档',
      content: '确认验收通过并归档？归档后设备状态恢复为正常。',
      success: async (res) => {
        if (!res.confirm) return
        try {
          await post(`/work-orders/${this.data.id}/archive`, {})
          wx.showToast({ title: '已归档', icon: 'success' })
          this.load()
        } catch (e) { /* ignore */ }
      }
    })
  },

  // ---- 取消 ----
  cancel() {
    wx.showModal({
      title: '取消工单',
      editable: true,
      placeholderText: '请填写取消原因',
      success: async (res) => {
        if (!res.confirm) return
        try {
          await post(`/work-orders/${this.data.id}/cancel`, { reason: res.content || '' })
          wx.showToast({ title: '工单已取消', icon: 'success' })
          this.load()
        } catch (e) { /* ignore */ }
      }
    })
  },

  // ---- 满意度评价 ----
  openRate() {
    this.setData({ showRate: true, rateScore: 5, rateComment: '' })
  },

  closeRate() {
    this.setData({ showRate: false })
  },

  pickStar(e) {
    this.setData({ rateScore: Number(e.currentTarget.dataset.s) || 5 })
  },

  onRateComment(e) {
    this.setData({ rateComment: e.detail.value })
  },

  async submitRate() {
    if (this.data.submitting) return
    this.setData({ submitting: true })
    try {
      await post(`/work-orders/${this.data.id}/rate`, {
        score: this.data.rateScore,
        comment: this.data.rateComment.trim()
      })
      wx.showToast({ title: '感谢评价', icon: 'success' })
      this.setData({ showRate: false })
      this.load()
    } catch (e) { /* ignore */ } finally {
      this.setData({ submitting: false })
    }
  },

  // ---- 派单 / 智能派单 ----
  async openAssign() {
    this.setData({ showAssign: true, assignLoading: true, assignCandidates: [], assignStrategy: '' })
    try {
      const rec = await get(`/work-orders/${this.data.id}/dispatch-recommend`)
      this.setData({
        assignCandidates: rec.candidates || [],
        assignStrategy: rec.strategy || ''
      })
    } catch (e) { /* 已提示 */ } finally {
      this.setData({ assignLoading: false })
    }
  },

  closeAssign() {
    this.setData({ showAssign: false })
  },

  async pickAssign(e) {
    if (this.data.submitting) return
    const assigneeId = e.currentTarget.dataset.uid
    this.setData({ submitting: true })
    try {
      await post(`/work-orders/${this.data.id}/assign`, { assigneeId })
      wx.showToast({ title: '派单成功', icon: 'success' })
      this.setData({ showAssign: false })
      this.load()
    } catch (e) { /* 已提示 */ } finally {
      this.setData({ submitting: false })
    }
  },

  async autoAssign() {
    if (this.data.submitting) return
    this.setData({ submitting: true })
    try {
      await post(`/work-orders/${this.data.id}/auto-assign`, {})
      wx.showToast({ title: '已按推荐派单', icon: 'success' })
      this.setData({ showAssign: false })
      this.load()
    } catch (e) { /* 已提示 */ } finally {
      this.setData({ submitting: false })
    }
  },

  // ---- AI 辅助诊断 ----
  aiAsk() {
    const d = this.data.detail
    wx.setStorageSync('ai_prefill', {
      deviceId: d.deviceId,
      orderId: this.data.id,
      q: `设备${d.deviceName}故障：${d.title}。现象：${d.description} 可能的原因和排查步骤是什么？`
    })
    wx.switchTab({ url: '/pages/ai/ai' })
  }
})