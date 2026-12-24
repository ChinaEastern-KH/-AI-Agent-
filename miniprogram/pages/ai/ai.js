const { get, post, postStream } = require('../../utils/request')

function formatAnswer(res, fallbackQuestion) {
  const cites = (res.citations || []).map((c) => ({
    title: c.title || '知识片段',
    sourceType: c.sourceType || '知识库',
    hybridScore: c.hybridScore,
    snippet: (c.content || '').slice(0, 110) + '…'
  }))
  const route = Array.isArray(res.route) ? res.route.join(' → ') : (res.route || '')
  return {
    role: 'assistant',
    content: res.answer || '（无回答）',
    citations: cites,
    metaText: [route ? '路由：' + route : '', res.duration_ms ? '耗时 ' + res.duration_ms + ' ms' : '', res.cached ? '命中缓存' : ''].filter(Boolean).join(' · '),
    rewritten: res.rewritten_query || ''
  }
}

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

    const payload = { question: text, deviceId, conversationId }
    const streamIdx = this.data.messages.length
    let streamedText = ''
    let doneRes = null
    let streamMeta = {}
    let streamError = ''
    const placeholder = { role: 'assistant', content: '', citations: [], streaming: true }

    const updateStreamMsg = (patch) => {
      const key = `messages[${streamIdx}]`
      this.setData({ [key]: Object.assign({}, this.data.messages[streamIdx], patch) })
    }

    try {
      // 优先走 SSE 分块流式（打字机效果）
      this.setData({ messages: this.data.messages.concat([placeholder]) })
      this.scrollBottom()
      await postStream('/ai/ask/stream', payload, (ev) => {
        if (!ev || !ev.type) return
        if (ev.type === 'meta') {
          streamMeta = ev
          if (ev.citations) updateStreamMsg({ citations: (ev.citations || []).map((c) => ({
            title: c.title || '知识片段', sourceType: c.sourceType || '知识库', hybridScore: c.hybridScore,
            snippet: (c.content || '').slice(0, 110) + '…'
          })) })
        } else if (ev.type === 'delta') {
          streamedText += ev.delta || ''
          updateStreamMsg({ content: streamedText })
          this.scrollBottom()
        } else if (ev.type === 'replace') {
          streamedText = ev.content || streamedText
          updateStreamMsg({ content: streamedText })
        } else if (ev.type === 'done') {
          doneRes = ev
          updateStreamMsg(formatAnswer(Object.assign({}, streamMeta, ev, { answer: ev.answer || streamedText }), text))
        } else if (ev.type === 'saved') {
          if (ev.conversationId) this.setData({ conversationId: ev.conversationId })
        } else if (ev.type === 'error') {
          streamError = ev.message || '流式生成异常'
        }
      }, { timeout: 240000 })

      if (streamError) throw new Error(streamError)
      if (!doneRes && !streamedText) {
        throw new Error('empty stream')
      }
      if (!doneRes) {
        updateStreamMsg(formatAnswer(Object.assign({}, streamMeta, { answer: streamedText }), text))
      }
      if (doneRes && doneRes.conversationId) this.setData({ conversationId: doneRes.conversationId })
      this.scrollBottom()
    } catch (e) {
      // 流式不可用时自动回退到非流式 /ai/ask，避免老版本基础库不支持 enableChunked
      try {
        const msgs = this.data.messages
        if (msgs.length > streamIdx && msgs[streamIdx].streaming) {
          this.setData({ messages: msgs.slice(0, streamIdx) })
        }
        const res = await post('/ai/ask', payload, { timeout: 240000 })
        this.setData({
          messages: this.data.messages.concat([formatAnswer(res, text)]),
          conversationId: res.conversationId || conversationId
        })
        this.scrollBottom()
      } catch (err) {
        this.setData({ messages: this.data.messages.slice(0, streamIdx) })
      }
    } finally {
      this.setData({ asking: false })
    }
  }
})