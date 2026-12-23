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

// ---- 预警中心 ----
export const getAlerts = (params) => request.get('/alerts', { params })
export const getAlertSummary = () => request.get('/alerts/summary')
export const evaluateAlerts = () => request.post('/alerts/evaluate')
export const handleAlert = (id, note) => request.post(`/alerts/${id}/handle`, { note })
export const ignoreAlert = (id, note) => request.post(`/alerts/${id}/ignore`, { note })
export const getAlertRules = () => request.get('/alerts/rules')
export const updateAlertRule = (id, data) => request.put(`/alerts/rules/${id}`, data)

// ---- 绩效统计 ----
export const getPerformanceStats = () => request.get('/stats/performance')

// ---- 知识图谱 ----
export const getGraphStats = () => request.get('/ai/graph/stats')
export const queryGraph = (data) => request.post('/ai/graph/query', data)
export const rebuildGraph = () => request.post('/ai/graph/rebuild')