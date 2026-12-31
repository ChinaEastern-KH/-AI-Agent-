import request from './request'

// ---- 认证 ----
export const login = (data) => request.post('/auth/login', data)
export const getMe = () => request.get('/auth/me')

// ---- 用户与角色 ----
export const getUsers = (params) => request.get('/users', { params })
export const createUser = (data) => request.post('/users', data)
export const updateUser = (id, data) => request.put(`/users/${id}`, data)
export const deleteUser = (id) => request.delete(`/users/${id}`)
export const getRoles = () => request.get('/roles')
export const getEngineers = () => request.get('/users/engineers')

// ---- 设备 ----
export const getDevices = (params) => request.get('/devices', { params })
export const getAllDevices = () => request.get('/devices/all')
export const getCategories = () => request.get('/device-categories')
export const getDevice = (id) => request.get(`/devices/${id}`)
export const createDevice = (data) => request.post('/devices', data)
export const updateDevice = (id, data) => request.put(`/devices/${id}`, data)
export const deleteDevice = (id) => request.delete(`/devices/${id}`)
export const getDeviceQrcode = (id) => request.get(`/devices/${id}/qrcode`, { responseType: 'blob' })

// ---- 工单 ----
export const getWorkOrders = (params) => request.get('/work-orders', { params })
export const getWorkOrder = (id) => request.get(`/work-orders/${id}`)
export const createWorkOrder = (data) => request.post('/work-orders', data)
export const assignWorkOrder = (id, assigneeId) => request.post(`/work-orders/${id}/assign`, { assigneeId })
export const acceptWorkOrder = (id) => request.post(`/work-orders/${id}/accept`)
export const completeWorkOrder = (id, data) => request.post(`/work-orders/${id}/complete`, data)
export const archiveWorkOrder = (id) => request.post(`/work-orders/${id}/archive`)
export const cancelWorkOrder = (id, reason) => request.post(`/work-orders/${id}/cancel`, { reason })
export const rateWorkOrder = (id, data) => request.post(`/work-orders/${id}/rate`, data)
export const getDispatchRecommend = (id) => request.get(`/work-orders/${id}/dispatch-recommend`)
export const autoAssignWorkOrder = (id) => request.post(`/work-orders/${id}/auto-assign`)

// ---- 备件 ----
export const getSpareParts = (params) => request.get('/spare-parts', { params })
export const createSparePart = (data) => request.post('/spare-parts', data)
export const updateSparePart = (id, data) => request.put(`/spare-parts/${id}`, data)
export const deleteSparePart = (id) => request.delete(`/spare-parts/${id}`)

// ---- 知识库 ----
export const getKnowledgeDocs = (params) => request.get('/knowledge/docs', { params })
export const getKnowledgeDoc = (id) => request.get(`/knowledge/docs/${id}`)
export const createKnowledgeDoc = (data) => request.post('/knowledge/docs', data)
export const updateKnowledgeDoc = (id, data) => request.put(`/knowledge/docs/${id}`, data)
export const deleteKnowledgeDoc = (id) => request.delete(`/knowledge/docs/${id}`)
export const reindexKnowledge = () => request.post('/knowledge/reindex')
export const searchKnowledge = (data) => request.post('/knowledge/search', data)

// ---- AI 诊断 ----
// AI 诊断可能由本地大模型生成（耗时可达 1~2 分钟），单独放宽超时
export const askAi = (data) => request.post('/ai/ask', data, { timeout: 240000 })
export const getAiConversations = () => request.get('/ai/conversations')
export const getAiMessages = (id) => request.get(`/ai/conversations/${id}/messages`)
export const deleteAiConversation = (id) => request.delete(`/ai/conversations/${id}`)
export const getAiStatus = () => request.get('/ai/status')

// ---- 文件上传 ----
export const uploadFile = (file) => {
  const fd = new FormData()
  fd.append('file', file)
  return request.post('/files/upload', fd, { headers: { 'Content-Type': 'multipart/form-data' } })
}

// ---- 看板 ----
export const getDashboard = () => request.get('/dashboard/summary')
export const getWorkbenchOverview = () => request.get('/workbench/overview')

// ---- 预警中心 ----
export const getAlerts = (params) => request.get('/alerts', { params })
export const getAlertSummary = () => request.get('/alerts/summary')
export const evaluateAlerts = () => request.post('/alerts/evaluate')
export const handleAlert = (id, note) => request.post(`/alerts/${id}/handle`, { note })
export const ignoreAlert = (id, note) => request.post(`/alerts/${id}/ignore`, { note })
export const getAlertRules = () => request.get('/alerts/rules')
export const updateAlertRule = (id, data) => request.put(`/alerts/rules/${id}`, data)

// ---- 设备风险预测与主动提醒 ----
export const getRiskOverview = () => request.get('/risk/overview')
export const evaluateRisk = () => request.post('/risk/evaluate')
export const getRiskAlerts = (params) => request.get('/risk/alerts', { params })
export const handleRiskAlert = (id, note, falsePositive) => request.post(`/risk/alerts/${id}/handle`, { note, falsePositive })
export const ignoreRiskAlert = (id, note, falsePositive = true) => request.post(`/risk/alerts/${id}/ignore`, { note, falsePositive })
export const getRiskModelCard = () => request.get('/risk/model-card')
export const getRiskModelConfig = () => request.get('/risk/model-config')
export const updateRiskModelConfig = (data) => request.put('/risk/model-config', data)
export const getRiskFeedbackStats = () => request.get('/risk/feedback/stats')
export const getRiskDataQuality = () => request.get('/risk/data-quality')
export const getRiskRul = () => request.get('/risk/rul')

// ---- 绩效统计与数据库备份 ----
export const getPerformanceStats = () => request.get('/stats/performance')
export const getBackups = () => request.get('/system/backups')
export const createBackupNow = () => request.post('/system/backup', {}, { timeout: 300000 })

// ---- AI 流式问答（SSE，打字机效果） ----
export async function askAiStream(data, handlers = {}) {
  const token = localStorage.getItem('aiops_token') || ''
  const ctrl = new AbortController()
  const timer = setTimeout(() => ctrl.abort(), 240000)
  let resp
  try {
    resp = await fetch('/api/ai/ask/stream', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}) },
      body: JSON.stringify(data),
      signal: ctrl.signal
    })
  } catch (e) {
    clearTimeout(timer)
    if (e.name === 'AbortError') throw new Error('流式请求超时')
    throw e
  }
  try {
    const ct = resp.headers.get('content-type') || ''
    if (!resp.ok || !ct.includes('text/event-stream') || !resp.body) {
      let msg = `流式请求失败（HTTP ${resp.status}）`
      try {
        const j = await resp.json()
        if (j.message) msg = j.message
      } catch (e) { /* ignore */ }
      throw new Error(msg)
    }
    const reader = resp.body.getReader()
    const decoder = new TextDecoder('utf-8')
    let buffer = ''
    const handleBlock = (block) => {
      const lines = block.split(/\r?\n/).filter((l) => l.startsWith('data:'))
      if (!lines.length) return
      const raw = lines.map((l) => l.slice(5).trimStart()).join('\n')
      let ev
      try {
        ev = JSON.parse(raw)
      } catch (e) { return }
      if (handlers.onEvent) handlers.onEvent(ev)
    }
    while (true) {
      const { value, done } = await reader.read()
      if (value) {
        buffer += decoder.decode(value, { stream: true })
        buffer = buffer.replace(/\r\n/g, '\n')
        const parts = buffer.split('\n\n')
        buffer = parts.pop() || ''
        parts.forEach(handleBlock)
      }
      if (done) {
        buffer += decoder.decode()
        if (buffer.trim()) handleBlock(buffer)
        break
      }
    }
  } finally {
    clearTimeout(timer)
  }
}

// ---- 知识图谱 ----
export const getGraphStats = () => request.get('/ai/graph/stats')
export const queryGraph = (data) => request.post('/ai/graph/query', data)
export const rebuildGraph = () => request.post('/ai/graph/rebuild')
// LLM 自动抽取「故障原因 / 维修方案」三元组 + 查看
export const extractGraphTriples = () => request.post('/ai/graph/extract', {}, { timeout: 900000 })
export const getGraphTriples = (fault) => request.get('/ai/graph/triples', { params: fault ? { fault } : {} })

// ---- 语音上报（ASR） ----
export const transcribeAudio = (blob, filename = 'voice.webm') => {
  const fd = new FormData()
  fd.append('file', blob, filename)
  return request.post('/ai/asr', fd, { headers: { 'Content-Type': 'multipart/form-data' }, timeout: 180000 })
}

// ---- 应急指挥大屏与跨部门调度 ----
export const getCommandOverview = () => request.get('/command/overview')
export const getCollabDepts = () => request.get('/command/depts')
export const getOrderCollabs = (orderId) => request.get(`/work-orders/${orderId}/collabs`)
export const createCollab = (orderId, data) => request.post(`/work-orders/${orderId}/collabs`, data)
export const updateCollabStatus = (id, data) => request.put(`/command/collabs/${id}/status`, data)

// ---- 多租户 ----
export const getTenants = () => request.get('/tenants')
export const createTenant = (data) => request.post('/tenants', data)
export const updateTenantStatus = (id, status) => request.put(`/tenants/${id}/status`, { status })

// ---- P0：遥测时序 / 设备健康档案 / 维保记录 ----
export const getTelemetryOverview = () => request.get('/telemetry/overview')
export const ingestTelemetry = (data) => request.post('/telemetry/ingest', data)
export const getDeviceTelemetry = (id, params) => request.get(`/devices/${id}/telemetry`, { params })
export const getHealthProfile = (id) => request.get(`/devices/${id}/health-profile`)
export const getMaintenanceRecords = (id) => request.get(`/devices/${id}/maintenance-records`)
export const addMaintenanceRecord = (id, data) => request.post(`/devices/${id}/maintenance-records`, data)

// ---- P0：风险提醒转预防性工单 ----
export const convertRiskAlertToWorkOrder = (id) => request.post(`/risk/alerts/${id}/to-work-order`, {})

// ---- P0：SLA / 值班 / 统一通知中心 ----
export const getSlaOverview = () => request.get('/sla/overview')
export const getSlaPolicies = () => request.get('/sla/policies')
export const updateSlaPolicy = (urgency, data) => request.put(`/sla/policies/${urgency}`, data)
export const evaluateSla = () => request.post('/sla/evaluate', {})
export const getOnCallList = (params) => request.get('/oncall', { params })
export const getOnCallToday = () => request.get('/oncall/today')
export const getOnCallCurrent = () => request.get('/oncall/current')
export const saveOnCall = (data) => request.post('/oncall', data)
export const updateOnCall = (id, data) => request.put(`/oncall/${id}`, data)
export const deleteOnCall = (id) => request.delete(`/oncall/${id}`)
export const getNotifications = (params) => request.get('/notifications', { params })
export const getNotificationSummary = () => request.get('/notifications/summary')
export const readNotification = (id) => request.post(`/notifications/${id}/read`, {})
export const readAllNotifications = () => request.post('/notifications/read-all', {})
export const sendNotification = (data) => request.post('/notifications/send', data)
// ---- 经验沉淀（P0）：运维经验案例库 ----
export const getOpsCases = (params) => request.get('/ops-cases', { params })
export const getOpsCaseStats = () => request.get('/ops-cases/stats')
export const getOpsCaseByOrder = (orderId) => request.get(`/ops-cases/by-order/${orderId}`)
export const getOpsCase = (id) => request.get(`/ops-cases/${id}`)
export const createOpsCaseFromOrder = (orderId) => request.post(`/ops-cases/from-order/${orderId}`, {})
export const updateOpsCase = (id, data) => request.put(`/ops-cases/${id}`, data)
export const submitOpsCase = (id) => request.post(`/ops-cases/${id}/submit`, {})
export const reviewOpsCase = (id, data) => request.post(`/ops-cases/${id}/review`, data)

// ---- 反馈驱动学习闭环（P1） ----
export const getLearningOverview = () => request.get('/learning/overview')
export const submitAiFeedback = (messageId, data) => request.post(`/ai/messages/${messageId}/feedback`, data)
export const getLearningFeedbacks = (params) => request.get('/learning/feedbacks', { params })
export const syncLearningSamples = () => request.post('/learning/sync', {})
export const getLearningSamples = (params) => request.get('/learning/samples', { params })
export const updateLearningSample = (id, data) => request.put(`/learning/samples/${id}`, data)
export const approveLearningSample = (id, data) => request.post(`/learning/samples/${id}/approve`, data || {})
export const rejectLearningSample = (id, data) => request.post(`/learning/samples/${id}/reject`, data || {})
export const exportLearningSamples = (data) => request.post('/learning/export', data || {}, { timeout: 180000 })
export const getLearningExports = () => request.get('/learning/exports')
export const downloadLearningExport = (fileName) => request.get(`/learning/exports/${encodeURIComponent(fileName)}`, { responseType: 'blob' })
export const getLearningIterations = () => request.get('/learning/iterations')
export const createLearningIteration = (data) => request.post('/learning/iterations', data)
export const updateLearningIteration = (id, data) => request.put(`/learning/iterations/${id}`, data)
export const publishLearningIteration = (id, data) => request.post(`/learning/iterations/${id}/publish`, data || {})
export const rollbackLearningIteration = (id, data) => request.post(`/learning/iterations/${id}/rollback`, data || {})
