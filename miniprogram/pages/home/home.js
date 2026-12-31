const { get } = require('../../utils/request')
const { roleText, STATUS_TAG } = require('../../utils/dict')

function quickActionsByRole(role) {
  if (role === 'ENGINEER') {
    return [
      { action: 'orders', name: '我的工单', desc: '待接单、维修中与待验收任务' },
      { action: 'report', name: '故障上报', desc: '现场发现异常时快速上报' },
      { action: 'devices', name: '设备台账', desc: '查看设备状态与位置信息' },
      { action: 'ai', name: '故障诊断', desc: '结合知识库排查故障原因' }
    ]
  }
  if (role === 'DISPATCHER' || role === 'ADMIN') {
    return [
      { action: 'orders', name: '工单调度', desc: '查看待派单与在办工单' },
      { action: 'devices', name: '设备台账', desc: '查看全厂设备运行状态' },
      { action: 'report', name: '代报故障', desc: '协助现场人员登记故障' },
      { action: 'ai', name: '故障诊断', desc: '快速查询故障处理建议' }
    ]
  }
  return [
    { action: 'scan', name: '扫码报修', desc: '扫描设备二维码快速上报' },
    { action: 'report', name: '故障上报', desc: '填写故障现象与现场照片' },
    { action: 'orders', name: '我的工单', desc: '仅查看本人上报的工单' },
    { action: 'devices', name: '设备台账', desc: '查看设备状态与运行信息' }
  ]
}

Page({
  data: {
    user: null,
    roleName: '',
    stats: [],
    quickActions: [],
    todoTitle: '待我处理',
    todoList: [],
    loading: false,
    loaded: false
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
      const ov = await get('/workbench/overview')
      const role = ov.role || 'OPERATOR'
      const groups = ov.todoGroups || []
      const first = groups[0] || { title: '待我处理', items: [] }
      const items = (first.items || []).map((item) => {
        let tagClass = STATUS_TAG[item.status] || 'tag-gray'
        if (!item.status && item.tagType === 'danger') tagClass = 'tag-red'
        else if (!item.status && item.tagType === 'warning') tagClass = 'tag-orange'
        else if (!item.status && item.tag) tagClass = 'tag-blue'
        return Object.assign({}, item, {
          tagClass,
          tagText: item.status || item.tag || '待处理',
          metaLine: [item.deviceName, item.orderNo || item.alertNo].filter(Boolean).join(' · '),
          extraLine: [item.createdAt, item.assigneeName ? '负责人 ' + item.assigneeName : ''].filter(Boolean).join(' · ')
        })
      })
      this.setData({
        roleName: ov.roleName || roleText(user.roles),
        stats: (ov.stats || []).slice(0, 3),
        quickActions: quickActionsByRole(role),
        todoTitle: first.title,
        todoList: items,
        loaded: true
      })
    } catch (e) {
      // 接口异常时仍保留角色化快捷入口，避免页面空白
      this.setData({
        quickActions: quickActionsByRole((user.roles || [])[0] || 'OPERATOR'),
        loaded: true
      })
    }
    this.setData({ loading: false })
  },

  onQuickTap(e) {
    const action = e.currentTarget.dataset.action
    if (action === 'scan') this.scanReport()
    else if (action === 'report') this.goReport()
    else if (action === 'devices') this.goDevices()
    else if (action === 'ai') this.goAi()
    else this.goOrders()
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
    const path = e.currentTarget.dataset.path
    if (path && path.indexOf('/alerts') >= 0) {
      wx.showToast({ title: '预警请在电脑端预警中心处理', icon: 'none' })
      return
    }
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
