const { get, post, postStream } = require('../../utils/request')

function mapCitation(c) {
  const raw = c.content || ''
  return {
    title: c.title || '知识片段',
    sourceType: c.sourceType || '',
    snippet: raw.length > 110 ? raw.slice(0, 110) + '…' : raw
  }
}

function formatTrace(trace) {
  return (trace || []).map((s) => ({
    agent: s.agent || '',
    action: s.action || '',
    status: s.status || '',
    summary: s.summary || '',
    durationMs: s.duration_ms || 0
  }))
}

function formatAnswer(res) {
  return {
    role: 'assistant',
    content: res.answer || '暂无回答',
    citations: (res.citations || []).map(mapCitation),
    steps: formatTrace(res.agent_trace),
    orchestration: res.orchestration || null,
    showTrace: false
  }
}

Page({
  data: {
    messages: [],
    question: '',
    devices: [],
    deviceNames: ['不关联设备'],
    deviceIndex: 0,
    asking: false,
    conversationId: null,
    scrollTo: '',
    suggestions: [
      '空压机排气温度偏高有哪些原因？',
      '空压机出现异响并伴随漏油如何排查？',
      '数控车床主轴振动异常怎么处理？',
      '离心泵振动超标、轴承温度高如何检修？',
      '皮带输送机跑偏打滑的原因及调整方法'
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
      this._pendingPrefill = prefill
      this.applyPrefill()
    }
  },

  // 设备列表异步加载：未就绪时暂存 prefill，加载完成后重放，避免首跳丢失设备关联
  applyPrefill() {
    const p = this._pendingPrefill
    if (!p || !this.data.devices.length) return
    const idx = this.data.devices.findIndex((d) => String(d.id) === String(p.deviceId))
    this.setData({
      question: p.q || '',
      deviceIndex: idx >= 0 ? idx + 1 : 0
    })
    this._pendingPrefill = null
  },

  async loadDevices() {
    try {
      const list = await get('/devices/all')
      this.setData({
        devices: list,
        deviceNames: ['不关联设备'].concat(list.map((d) => `${d.name}（${d.deviceNo}）`))
      })
      this.applyPrefill()
    } catch (e) { /* ignore */ }
  },

  onInput(e) {
    this.setData({ question: e.detail.value })
  },

  onDeviceChange(e) {
    this.setData({ deviceIndex: Number(e.detail.value) })
  },

  // 展开/收起本条回答的“诊断过程”（跨角色 Agent 协作步骤，不显示内部测试信息）
  toggleTrace(e) {
    const idx = Number(e.currentTarget.dataset.idx)
    const key = `messages[${idx}].showTrace`
    this.setData({ [key]: !this.data.messages[idx].showTrace })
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
      // 优先使用分块流式返回
      this.setData({ messages: this.data.messages.concat([placeholder]) })
      this.scrollBottom()
      await postStream('/ai/ask/stream', payload, (ev) => {
        if (!ev || !ev.type) return
        if (ev.type === 'meta') {
          streamMeta = ev
          if (ev.citations) updateStreamMsg({ citations: (ev.citations || []).map(mapCitation) })
        } else if (ev.type === 'delta') {
          streamedText += ev.delta || ''
          updateStreamMsg({ content: streamedText })
          this.scrollBottom()
        } else if (ev.type === 'replace') {
          streamedText = ev.content || streamedText
          updateStreamMsg({ content: streamedText })
        } else if (ev.type === 'done') {
          doneRes = ev
          updateStreamMsg(formatAnswer(Object.assign({}, streamMeta, ev, { answer: ev.answer || streamedText })))
        } else if (ev.type === 'saved') {
          if (ev.conversationId) this.setData({ conversationId: ev.conversationId })
        } else if (ev.type === 'error') {
          streamError = ev.message || '服务暂时不可用，请稍后重试'
        }
      }, { timeout: 240000 })

      if (streamError) throw new Error(streamError)
      if (!doneRes && !streamedText) {
        throw new Error('empty stream')
      }
      if (!doneRes) {
        updateStreamMsg(formatAnswer(Object.assign({}, streamMeta, { answer: streamedText })))
      }
      if (doneRes && doneRes.conversationId) this.setData({ conversationId: doneRes.conversationId })
      this.scrollBottom()
    } catch (e) {
      // 流式不可用时回退到普通请求
      try {
        const msgs = this.data.messages
        if (msgs.length > streamIdx && msgs[streamIdx].streaming) {
          this.setData({ messages: msgs.slice(0, streamIdx) })
        }
        const res = await post('/ai/ask', payload, { timeout: 240000 })
        this.setData({
          messages: this.data.messages.concat([formatAnswer(res)]),
          conversationId: res.conversationId || conversationId
        })
        this.scrollBottom()
      } catch (err) {
        // 弱网兜底：清掉未完成的占位消息，并把问题回填到输入框，避免用户重新输入
        this.setData({ messages: this.data.messages.slice(0, streamIdx), question: this.data.question || text })
        wx.showToast({ title: '网络不稳定，问题已保留，请稍后重试', icon: 'none' })
      }
    } finally {
      this.setData({ asking: false })
    }
  }
})
