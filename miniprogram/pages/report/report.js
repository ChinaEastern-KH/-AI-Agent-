const { get, post, uploadImage, uploadAudio } = require('../../utils/request')

const FAULT_TYPES = ['机械故障', '电气故障', '液压故障', '润滑故障', '过热故障', '异响/振动', '泄漏', '控制系统故障', '其他']

Page({
  data: {
    devices: [],
    deviceIndex: -1,
    deviceNames: [],
    faultTypes: FAULT_TYPES,
    faultIndex: 0,
    urgencies: ['高', '中', '低'],
    urgency: '中',
    title: '',
    description: '',
    imageUrl: '',
    localImage: '',
    uploading: false,
    submitting: false,
    deviceFromScan: false,
    recording: false,
    transcribing: false,
    recSeconds: 0
  },

  onLoad(options) {
    // 语音输入：初始化录音管理器（mp3 / 16k 单声道，最长 60 秒）
    this._rec = wx.getRecorderManager()
    this._rec.onStart(() => {
      this.setData({ recording: true, recSeconds: 0 })
      this._recTimer = setInterval(() => {
        const s = (this.data.recSeconds || 0) + 1
        this.setData({ recSeconds: s })
        if (s >= 60) this.stopVoice()
      }, 1000)
    })
    this._rec.onStop(async (res) => {
      if (this._recTimer) { clearInterval(this._recTimer); this._recTimer = null }
      this.setData({ recording: false })
      if (!res || !res.tempFilePath) return
      if (res.duration && res.duration < 800) { wx.showToast({ title: '录音时间太短', icon: 'none' }); return }
      this.setData({ transcribing: true })
      try {
        const data = await uploadAudio(res.tempFilePath)
        const text = (data.text || '').trim()
        if (text) {
          const desc = this.data.description.trim()
          this.setData({ description: desc ? `${desc} ${text}` : text })
          wx.showToast({ title: '语音识别完成', icon: 'success' })
        } else {
          wx.showToast({ title: '未识别到语音内容', icon: 'none' })
        }
      } catch (e) { /* 已提示 */ } finally {
        this.setData({ transcribing: false })
      }
    })
    this._rec.onError((e) => {
      if (this._recTimer) { clearInterval(this._recTimer); this._recTimer = null }
      this.setData({ recording: false })
      wx.showToast({ title: '录音失败：' + ((e && e.errMsg) || '请检查麦克风权限'), icon: 'none' })
    })
    this.loadDevices(options)
  },

  onUnload() {
    if (this._recTimer) clearInterval(this._recTimer)
    if (this.data.recording && this._rec) { try { this._rec.stop() } catch (e) { /* ignore */ } }
  },

  async loadDevices(options = {}) {
    try {
      // 停用 / 报废设备不允许报修（后端同样校验）
      const list = (await get('/devices/all')).filter((d) => d.status === '正常' || d.status === '维修中')
      const names = list.map((d) => `${d.name}（${d.deviceNo} · ${d.location}）`)
      this.setData({ devices: list, deviceNames: names })
      if (options.deviceId) {
        const idx = list.findIndex((d) => String(d.id) === String(options.deviceId))
        if (idx >= 0) this.setData({ deviceIndex: idx, deviceFromScan: true })
      }
    } catch (e) { /* ignore */ }
  },

  toggleVoice() {
    if (this.data.transcribing) { wx.showToast({ title: '正在识别中，请稍候', icon: 'none' }); return }
    if (this.data.recording) { this.stopVoice(); return }
    wx.authorize({
      scope: 'scope.record',
      success: () => {
        this._rec.start({ duration: 60000, format: 'mp3', sampleRate: 16000, numberOfChannels: 1, encodeBitRate: 48000 })
      },
      fail: () => wx.showToast({ title: '需要麦克风权限才能语音上报', icon: 'none' })
    })
  },

  stopVoice() {
    if (this._recTimer) { clearInterval(this._recTimer); this._recTimer = null }
    try { this._rec.stop() } catch (e) { this.setData({ recording: false }) }
  },

  onInput(e) {
    this.setData({ [e.currentTarget.dataset.field]: e.detail.value })
  },

  onDeviceChange(e) {
    this.setData({ deviceIndex: Number(e.detail.value) })
  },

  onFaultChange(e) {
    this.setData({ faultIndex: Number(e.detail.value) })
  },

  setUrgency(e) {
    this.setData({ urgency: e.currentTarget.dataset.value })
  },

  chooseImage() {
    wx.chooseMedia({
      count: 1,
      mediaType: ['image'],
      sourceType: ['camera', 'album'],
      success: async (res) => {
        const filePath = res.tempFiles[0].tempFilePath
        this.setData({ localImage: filePath, uploading: true })
        try {
          const data = await uploadImage(filePath)
          this.setData({ imageUrl: data.url })
        } catch (e) { /* ignore */ } finally {
          this.setData({ uploading: false })
        }
      }
    })
  },

  async submit() {
    const { devices, deviceIndex, title, description, faultTypes, faultIndex, urgency, imageUrl } = this.data
    if (deviceIndex < 0) { wx.showToast({ title: '请选择故障设备', icon: 'none' }); return }
    if (!title.trim()) { wx.showToast({ title: '请填写故障标题', icon: 'none' }); return }
    if (!description.trim()) { wx.showToast({ title: '请填写故障描述', icon: 'none' }); return }
    if (this.data.uploading) { wx.showToast({ title: '图片上传中，请稍候', icon: 'none' }); return }
    this.setData({ submitting: true })
    try {
      const order = await post('/work-orders', {
        deviceId: devices[deviceIndex].id,
        title: title.trim(),
        description: description.trim(),
        faultType: faultTypes[faultIndex],
        urgency,
        imageUrl: imageUrl || null
      })
      wx.showToast({ title: '工单已提交', icon: 'success' })
      setTimeout(() => {
        wx.redirectTo({ url: '/pages/order-detail/order-detail?id=' + order.id })
      }, 500)
    } catch (e) { /* ignore */ } finally {
      this.setData({ submitting: false })
    }
  }
})