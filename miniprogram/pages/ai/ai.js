const { get, post } = require('../../utils/request')

Page({
  data: {
    messages: [],
    question: '',
    devices: [],
    deviceNames: ['不关联设备（仅知识库问答）'],
    deviceIndex: 0,
    asking: false,
    conversationId: null,
    scrollTo: '',
    suggestions: [
      '1号空压机排气温度高是什么原因？',
      '空压机异响并伴随漏油应该怎么排查？',
      '数控车床主轴异常振动的处理步骤',
      '离心泵振动超标、轴承温度高如何检修？',
      '皮带输送机跑偏和打滑的原因及调整方法'
    ]
  },

  onLoad() {
    this.loadDevices()
  },

  onShow() {
    if (!wx.getStorageSync('aiops_token')) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    const prefill = wx.getStorageSync('ai_prefill')
    if (prefill) {
      wx.removeStorageSync('ai_prefill')
      const idx = this.data.devices.findIndex((d) => String(d.id) === String(prefill.deviceId))
      this.setData({
        question: prefill.q || '',
        deviceIndex: idx >= 0 ? idx + 1 : 0
      })
    }
  },

  async loadDevices() {
    try {
      const list = await get('/devices/all')
      this.setData({
        devices: list,
        deviceNames: ['不关联设备（仅知识库问答）'].concat(list.map((d) => `${d.name}（${d.deviceNo}）`))
      })
    } catch (e) { /* ignore */ }
  },

  onInput(e) {
    this.setData({ question: e.detail.value })
  },

  onDeviceChange(e) {
    this.setData({ deviceIndex: Number(e.detail.value) })
  },

  tapSuggestion(e) {
    this.setData({ question: e.currentTarget.dataset.q })
    this.send()
  },

  newChat() {
    this.setData({ messages: [], conversationId: null })
  },

  scrollBottom() {
    const msgs = this.data.messages
    if (msgs.length) this.setData({ scrollTo: 'm' + (msgs.length - 1) })
  },

  async send() {
    const text = (this.data.question || '').trim()
    if (!text || this.data.asking) return
    const { devices, deviceIndex, messages, conversationId } = this.data
    const deviceId = deviceIndex > 0 ? devices[deviceIndex - 1].id : null

    const next = messages.concat([{ role: 'user', content: text, citations: [] }])
    this.setData({ messages: next, question: '', asking: true })
    this.scrollBottom()

    try {
      const res = await post('/ai/ask', { question: text, deviceId, conversationId }, { timeout: 240000 })
      const cites = (res.citations || []).map((c) => ({
        title: c.title || '知识片段',
        sourceType: c.sourceType || '知识库',
        hybridScore: c.hybridScore,
        snippet: (c.content || '').slice(0, 110) + '…'
      }))
      const route = Array.isArray(res.route) ? res.route.join(' → ') : (res.route || '')
      const answer = {
        role: 'assistant',
        content: res.answer || '（无回答）',
        citations: cites,
        metaText: [route ? '路由：' + route : '', res.duration_ms ? '耗时 ' + res.duration_ms + ' ms' : '', res.cached ? '命中缓存' : ''].filter(Boolean).join(' · '),
        rewritten: res.rewritten_query || ''
      }
      this.setData({
        messages: this.data.messages.concat([answer]),
        conversationId: res.conversationId || conversationId
      })
      this.scrollBottom()
    } catch (e) {
      this.setData({ messages: this.data.messages.slice(0, -1) })
    } finally {
      this.setData({ asking: false })
    }
  }
})