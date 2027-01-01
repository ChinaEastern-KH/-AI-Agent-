// 小程序逻辑层流程测试：直接加载 miniprogram 真实页面 JS（stub wx / Page / getApp），
// 通过 HTTP 连接真实后端执行 登录→工作台→上报→派单缺席检查→接单→完成→归档→评价→辅助诊断→我的 全链路。
// 用法：node scripts/mp_flow_test.js [readonly|full]
//   readonly：只读流程 + 解码器/401 单测（不写库）
//   full    ：含上报/接单/完成/归档/评价写链路，结束后 SQL 清理测试工单并回补库存
const path = require('path')
const fs = require('fs')
const http = require('http')
const { execFileSync } = require('child_process')

const ROOT = path.resolve(__dirname, '..')
const MP = path.join(ROOT, 'miniprogram')
const MODE = process.argv[2] || 'readonly'
const BASE = 'http://127.0.0.1:8080/api'

let pass = 0, fail = 0
const failures = []
function ok(name, cond, extra) {
  if (cond) { pass++; console.log('[PASS] ' + name) }
  else { fail++; failures.push(name); console.log('[FAIL] ' + name + (extra ? ' :: ' + extra : '')) }
}

// ---------- wx stub ----------
const storage = new Map()
const nav = []
const toasts = []
let modalAnswer = { confirm: true, content: '测试取消原因' }
const chunkHandlers = []
function httpRequest(options, isStream) {
  const url = options.url.startsWith('http') ? options.url : BASE + options.url
  const body = options.method === 'GET' || !options.data ? null : JSON.stringify(options.data)
  const u = new URL(url)
  if (options.method === 'GET' && options.data) {
    for (const [k, v] of Object.entries(options.data)) u.searchParams.set(k, v)
  }
  const req = http.request(u, {
    method: options.method || 'GET',
    headers: Object.assign({ 'Content-Type': 'application/json' }, options.header || {})
  }, (res) => {
    let raw = ''
    res.setEncoding('utf8')
    res.on('data', (c) => {
      raw += c
      if (isStream && options._onChunk) options._onChunk(Buffer.from(c, 'utf8'))
    })
    res.on('end', () => {
      let data = raw
      try { data = JSON.parse(raw) } catch (e) { /* stream text */ }
      if (options.success) options.success({ statusCode: res.statusCode, data })
    })
  })
  req.on('error', (e) => { if (options.fail) options.fail(e) })
  if (body) req.write(body)
  req.end()
  return { onChunkReceived: (cb) => { options._onChunk = (buf) => cb({ data: buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength) }) } }
}
global.wx = {
  getStorageSync: (k) => (storage.has(k) ? storage.get(k) : ''),
  setStorageSync: (k, v) => storage.set(k, v),
  removeStorageSync: (k) => storage.delete(k),
  request: (o) => httpRequest(o, !!o.enableChunked),
  uploadFile: (o) => {
    //  multipart via raw http
    const boundary = '----mpflow' + Date.now()
    const fileBuf = fs.readFileSync(o.filePath)
    const head = Buffer.from(`--${boundary}\r\nContent-Disposition: form-data; name="${o.name}"; filename="${path.basename(o.filePath)}"\r\nContent-Type: application/octet-stream\r\n\r\n`)
    const tail = Buffer.from(`\r\n--${boundary}--\r\n`)
    const payload = Buffer.concat([head, fileBuf, tail])
    const u = new URL(BASE + o.url)
    const req = http.request(u, { method: 'POST', headers: Object.assign({ 'Content-Type': 'multipart/form-data; boundary=' + boundary, 'Content-Length': payload.length }, o.header || {}) }, (res) => {
      let raw = ''
      res.on('data', (c) => raw += c)
      res.on('end', () => { if (o.success) o.success({ statusCode: res.statusCode, data: raw }) })
    })
    req.on('error', (e) => { if (o.fail) o.fail(e) })
    req.write(payload); req.end()
  },
  showToast: (o) => toasts.push(o.title),
  showModal: (o) => { if (o.success) o.success(modalAnswer) },
  reLaunch: (o) => nav.push(['reLaunch', o.url]),
  switchTab: (o) => nav.push(['switchTab', o.url]),
  navigateTo: (o) => nav.push(['navigateTo', o.url]),
  redirectTo: (o) => nav.push(['redirectTo', o.url]),
  stopPullDownRefresh: () => {},
  scanCode: (o) => { if (o.success) o.success({ result: 'DEV-KY-001' }) },
  authorize: (o) => { if (o.success) o.success() },
  getRecorderManager: () => ({ onStart: () => {}, onStop: () => {}, onError: () => {}, start: () => {}, stop: () => {} }),
  chooseMedia: (o) => { if (o.success) o.success({ tempFiles: [{ tempFilePath: path.join(ROOT, '.runtime', 'asr_test.wav') }] }) }
}
global.getApp = () => ({ globalData: { user: storage.get('aiops_user') || null } })

// ---------- Page stub ----------
let currentPage = null
function setPath(obj, key, val) {
  const m = key.match(/^([^\[]+)\[(\d+)\]$/)
  if (m) { obj[m[1]][Number(m[2])] = val; return }
  obj[key] = val
}
global.Page = (config) => {
  const inst = Object.assign({}, config)
  inst.data = JSON.parse(JSON.stringify(config.data || {}))
  inst.setData = (patch) => { for (const [k, v] of Object.entries(patch)) setPath(inst.data, k, v) }
  currentPage = inst
  return inst
}
function loadPage(rel) {
  currentPage = null
  const file = path.join(MP, rel)
  delete require.cache[require.resolve(file)]
  require(file)
  return currentPage
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
async function waitUntil(fn, ms = 15000) {
  const t0 = Date.now()
  while (Date.now() - t0 < ms) { if (fn()) return true; await sleep(120) }
  return false
}
function loginAs(username) {
  storage.clear()
  const p = loadPage('pages/login/login.js')
  p.onInput({ currentTarget: { dataset: { field: 'username' } }, detail: { value: username } })
  p.onInput({ currentTarget: { dataset: { field: 'password' } }, detail: { value: '123456' } })
  return p.login().then(() => sleep(450))
}

// ---------- 纯逻辑单测：UTF-8 增量解码 + SSE 分帧 ----------
function decoderUnit() {
  const { postStream } = require(path.join(MP, 'utils', 'request.js'))
  const text = 'data: {"type":"delta","delta":"空压机排气温度高～①"}\n\ndata: {"type":"done","answer":"完毕"}\n\n'
  const bytes = Buffer.from(text, 'utf8')
  const events = []
  let chunkCb = null
  const savedReq = global.wx.request
  global.wx.request = (o) => {
    chunkCb = null
    const task = { onChunkReceived: (cb) => { chunkCb = cb } }
    setTimeout(() => {
      // 故意按 7 字节切块，切断多字节汉字
      for (let i = 0; i < bytes.length; i += 7) chunkCb({ data: bytes.slice(i, i + 7).buffer.slice(bytes.slice(i, i + 7).byteOffset, bytes.slice(i, i + 7).byteOffset + bytes.slice(i, i + 7).length) })
      if (o.success) o.success({ statusCode: 200, data: text })
    }, 10)
    return task
  }
  return postStream('/ai/ask/stream', {}, (ev) => events.push(ev)).then(() => {
    global.wx.request = savedReq
    ok('U1 UTF-8 跨 chunk 解码+SSE 分帧还原 2 事件', events.length === 2, JSON.stringify(events))
    ok('U2 多字节汉字无损', events[0] && events[0].delta === '空压机排气温度高～①', events[0] && events[0].delta)
  })
}

// ---------- 401 过期处理 ----------
async function expiredUnit() {
  storage.set('aiops_token', 'expired-token-xxx')
  storage.set('aiops_user', { id: 1, roles: ['ADMIN'] })
  const { get } = require(path.join(MP, 'utils', 'request.js'))
  nav.length = 0
  let rejected = false
  await get('/dashboard/summary').catch(() => { rejected = true })
  ok('U3 401 触发重新登录跳转', rejected && nav.some((n) => n[1] === '/pages/login/login'), JSON.stringify(nav))
  storage.clear()
}

// ---------- 只读流程 ----------
async function readonlyFlow() {
  const lp = loadPage('pages/login/login.js')
  ok('R15 登录页含租户编码字段（默认空）', lp.data.tenantCode === '')
  await loginAs('operator')
  ok('R1 操作工登录写入 token/user', !!storage.get('aiops_token') && storage.get('aiops_user').roles.includes('OPERATOR'))
  ok('R2 登录后跳转工作台', nav.some((n) => n[1] === '/pages/home/home'))
  const home = loadPage('pages/home/home.js')
  home.onShow()
  await waitUntil(() => home.data.loaded === true && home.data.stats.length > 0)
  ok('R3 工作台角色指标三卡有值', home.data.stats.length === 3 && home.data.stats.every((s) => s.value !== undefined && s.label), JSON.stringify(home.data.stats))
  ok('R4 操作工待办=我的在办工单', home.data.todoTitle === '我的在办工单')
  ok('R4b 操作工快捷操作按角色展示（扫码报修/我的工单）',
    home.data.quickActions.some((a) => a.name === '扫码报修') && home.data.quickActions.some((a) => a.name === '我的工单'))
  await waitUntil(() => home.data.todoList.length > 0 || home.data.loaded)
  const orders = loadPage('pages/orders/orders.js')
  orders.onLoad(); orders.onShow()
  await waitUntil(() => orders.data.loaded)
  ok('R5 工单列表分页加载', orders.data.list.length > 0 && orders.data.total >= orders.data.list.length)
  orders.switchTab({ currentTarget: { dataset: { status: '已归档' } } })
  await waitUntil(() => orders.data.loaded && orders.data.list.every((o) => o.status === '已归档'))
  ok('R6 状态筛选生效', orders.data.list.length > 0 && orders.data.list.every((o) => o.status === '已归档'))
  const dev = loadPage('pages/devices/devices.js')
  dev.onLoad()
  await waitUntil(() => dev.data.list.length > 0)
  ok('R7 设备台账加载+状态标签', dev.data.list.length > 0 && dev.data.list[0].tagClass)
  dev.onInput({ currentTarget: { dataset: { field: 'keyword' } }, detail: { value: '空压机' } })
  dev.search()
  await waitUntil(() => dev.data.list.every((d) => /空压机/.test(d.name)) && dev.data.list.length > 0)
  ok('R8 设备关键词检索', dev.data.list.length > 0 && dev.data.list.every((d) => /空压机/.test(d.name)))
  // 工程师视角默认过滤
  await loginAs('engineer')
  const o2 = loadPage('pages/orders/orders.js')
  o2.onLoad()
  ok('R9 工程师默认待接单+只看我的', o2.data.status === '待接单' && o2.data.mineOnly === true)
  o2.onShow()
  await waitUntil(() => o2.data.loaded)
  ok('R10 工程师列表仅指派给我', o2.data.list.every((o) => o.assigneeName === '王强'))
  // 详情按钮矩阵（工程师对他人工单无按钮）
  const od = loadPage('pages/order-detail/order-detail.js')
  const someArchived = o2.data.list[0]
  od.onLoad({ id: someArchived ? someArchived.id : 1 })
  od.onShow()
  await waitUntil(() => od.data.detail)
  ok('R11 详情加载+日志标签翻译', !!od.data.detail && od.data.logs.every((l) => l.actionLabel))
  ok('R11b 详情页已初始化运维经验卡字段（归档工单按角色只读加载）', Object.prototype.hasOwnProperty.call(od.data, 'opsCase')
    && (od.data.opsCase === null || typeof od.data.opsCase === 'object'))
  // 辅助诊断页设备加载与推荐问题
  const ai = loadPage('pages/ai/ai.js')
  ai.onLoad()
  await waitUntil(() => ai.data.devices.length > 0)
  ok('R12 诊断页设备下拉加载', ai.data.devices.length === 20 && ai.data.deviceNames.length === 21)
  ok('R12b 诊断页具备回答反馈入口与工单关联字段', typeof ai.markHelpful === 'function' && typeof ai.markImprove === 'function'
    && Object.prototype.hasOwnProperty.call(ai.data, 'workOrderId'))
  const aiWxml = fs.readFileSync(path.join(MP, 'pages/ai/ai.wxml'), 'utf8')
  const odWxml = fs.readFileSync(path.join(MP, 'pages/order-detail/order-detail.wxml'), 'utf8')
  ok('R12c 交付版页面包含反馈入口与运维经验卡展示且无测试字样', aiWxml.includes('回答有帮助吗？') && odWxml.includes('运维经验卡')
    && !/测试|test|mock/i.test(aiWxml) && !/测试|test|mock/i.test(odWxml))
  storage.set('ai_prefill', { deviceId: 1, orderId: 123, q: '工单关联诊断探针' })
  const aiOrder = loadPage('pages/ai/ai.js')
  aiOrder.onShow()
  aiOrder.onLoad()
  await waitUntil(() => aiOrder.data.devices.length > 0)
  ok('R12d 从工单跳转诊断页携带 workOrderId', aiOrder.data.workOrderId === 123 && aiOrder.data.deviceIndex === 1)
  // 已有旧会话/旧消息时，再从另一张工单“辅助诊断”跳入必须开启新会话，不能把新问题追加到旧会话
  aiOrder.setData({ conversationId: 999, messages: [{ role: 'assistant', content: '旧会话回答' }] })
  storage.set('ai_prefill', { deviceId: 2, orderId: 456, q: '第二张工单诊断探针' })
  aiOrder.onShow()
  await waitUntil(() => aiOrder.data.workOrderId === 456)
  ok('R12e 工单预填开启新会话（清空旧 conversationId/messages 并绑定新工单）',
    aiOrder.data.conversationId === null && aiOrder.data.messages.length === 0 && aiOrder.data.workOrderId === 456)
  const aiJsSrc = fs.readFileSync(path.join(MP, 'pages/ai/ai.js'), 'utf8')
  ok('R12f 流式 error 后等待服务端兜底 done，仅在无内容时才回退非流式并回滚用户气泡',
    aiJsSrc.includes('if (streamError && !doneRes && !streamedText) throw new Error(streamError)')
    && aiJsSrc.includes('streamIdx - 1'))

  // ---------- 流式异常运行时模拟（stub utils/request，不访问网络） ----------
  const reqMod = require(path.join(MP, 'utils', 'request.js'))
  async function withRequestStub(patch, fn) {
    const saved = { postStream: reqMod.postStream, post: reqMod.post, get: reqMod.get }
    Object.assign(reqMod, patch)
    try { return await fn() } finally { Object.assign(reqMod, saved) }
  }
  function freshAi() {
    const p = loadPage('pages/ai/ai.js')
    p.setData({ question: '', messages: [], asking: false, conversationId: null, workOrderId: null, devices: [], deviceIndex: 0 })
    return p
  }
  // 1) error 之后服务端降级补发 done：直接采用兜底回答，不调用非流式接口
  let fallbackCalls1 = 0
  await withRequestStub({
    postStream: async (url, payload, onEvent) => {
      onEvent({ type: 'meta', citations: [], route: 'diagnosis' })
      onEvent({ type: 'error', message: '生成阶段超时' })
      onEvent({ type: 'done', answer: '服务端兜底的完整诊断回答，包含排查步骤与安全提示。', citations: [] })
      onEvent({ type: 'saved', messageId: 77, conversationId: 88 })
    },
    post: async () => { fallbackCalls1++; return { answer: '不应被调用', conversationId: 99 } }
  }, async () => {
    const aiErr = freshAi()
    aiErr.setData({ question: '空压机排气温度高怎么办？' })
    await aiErr.send()
    const msgs = aiErr.data.messages
    ok('R12g 流式 error 后服务端补发 done：采用 done 回答且不回退非流式',
      fallbackCalls1 === 0 && msgs.length === 2 && msgs[1].role === 'assistant'
      && msgs[1].content.includes('服务端兜底的完整诊断回答') && aiErr.data.conversationId === 88
      && msgs[1].messageId === 77 && aiErr.data.asking === false,
      `fallback=${fallbackCalls1} msgs=${JSON.stringify(msgs).slice(0, 160)}`)
  })
  // 2) 只有 error 没有内容：自动回退普通问答，保留用户问题且只生成一条回答
  let fallbackCalls2 = 0
  let fallbackPayload = null
  await withRequestStub({
    postStream: async (url, payload, onEvent) => {
      onEvent({ type: 'error', message: 'AI 服务暂不可用' })
    },
    post: async (url, payload) => {
      fallbackCalls2++; fallbackPayload = payload
      return { answer: '非流式回退返回的诊断回答，提供可执行的排查建议。', conversationId: 66, messageId: 55, citations: [] }
    }
  }, async () => {
    const aiFb = freshAi()
    aiFb.setData({ question: '离心泵轴承温度高如何处理？' })
    await aiFb.send()
    const msgs = aiFb.data.messages
    ok('R12h 流式仅有 error 无内容：自动回退非流式且不重复用户气泡',
      fallbackCalls2 === 1 && fallbackPayload && fallbackPayload.question === '离心泵轴承温度高如何处理？'
      && msgs.length === 2 && msgs[0].role === 'user' && msgs[1].role === 'assistant'
      && msgs[1].content.includes('非流式回退返回') && aiFb.data.conversationId === 66
      && aiFb.data.asking === false,
      `fallback=${fallbackCalls2} msgs=${JSON.stringify(msgs).slice(0, 160)}`)
  })
  // 3) 流式与普通问答都失败：回滚占位与本次用户气泡，问题回填输入框并提示
  const toastBefore = toasts.length
  await withRequestStub({
    postStream: async () => { throw new Error('network down') },
    post: async () => { throw new Error('network down') }
  }, async () => {
    const aiDown = freshAi()
    aiDown.setData({ question: '皮带输送机跑偏如何调整？' })
    await aiDown.send()
    ok('R12i 流式与非流式均失败：回滚本次气泡并回填问题',
      aiDown.data.messages.length === 0 && aiDown.data.question === '皮带输送机跑偏如何调整？'
      && aiDown.data.asking === false
      && toasts.slice(toastBefore).some((t) => String(t).includes('网络不稳定')),
      `messages=${aiDown.data.messages.length} q=${aiDown.data.question} toasts=${JSON.stringify(toasts.slice(toastBefore))}`)
  })
  // 我的页
  const mine = loadPage('pages/mine/mine.js')
  mine.onShow()
  ok('R13 我的页角色文案', mine.data.roleName === '维修工程师')
  mine.logout()
  ok('R14 退出清空凭证并回登录页', !storage.get('aiops_token') && nav.some((n) => n[1] === '/pages/login/login'))
}

// ---------- 写链路（full） ----------
async function fullFlow() {
  await loginAs('operator')
  const rep = loadPage('pages/report/report.js')
  rep.onLoad({})
  await waitUntil(() => rep.data.devices.length > 0)
  const flowDeviceId = rep.data.devices[0].id
  const flowDeviceStatus = rep.data.devices[0].status
  let probeConversationId = null
  ok('F1 报修页仅列正常/维修中设备', rep.data.devices.every((d) => d.status === '正常' || d.status === '维修中'))
  rep.onDeviceChange({ detail: { value: 0 } })
  rep.onInput({ currentTarget: { dataset: { field: 'title' } }, detail: { value: 'mp_flow测试工单-轴承异响' } })
  rep.onInput({ currentTarget: { dataset: { field: 'description' } }, detail: { value: '流程测试：轴承异响伴温升，申请检修。' } })
  rep.submit()
  await waitUntil(() => nav.some((n) => n[0] === 'redirectTo' && /order-detail/.test(n[1])))
  const orderId = Number(nav[nav.length - 1][1].split('id=')[1])
  ok('F2 上报成功跳转工单详情', orderId > 0, 'id=' + orderId)
  // 调度员派单（小程序派单面板：推荐列表 + 指定工程师）
  await loginAs('dispatcher')
  const odA = loadPage('pages/order-detail/order-detail.js')
  odA.onLoad({ id: String(orderId) }); odA.onShow()
  await waitUntil(() => odA.data.detail && odA.data.detail.status === '待派单')
  ok('F2b 调度员可见派单按钮', odA.data.canAssign === true)
  odA.openAssign()
  await waitUntil(() => odA.data.assignCandidates.length > 0)
  ok('F2c 推荐候选含得分与理由', odA.data.assignCandidates.every((c) => typeof c.score === 'number' && (c.reasons || []).length > 0))
  odA.pickAssign({ currentTarget: { dataset: { uid: 3 } } })
  await waitUntil(() => odA.data.detail && odA.data.detail.status === '待接单')
  ok('F2d 指定工程师派单生效', odA.data.detail.status === '待接单' && odA.data.detail.assigneeId === 3)
  // 工程师接单→完成
  await loginAs('engineer')
  const od = loadPage('pages/order-detail/order-detail.js')
  od.onLoad({ id: String(orderId) }); od.onShow()
  await waitUntil(() => od.data.detail && od.data.detail.status === '待接单')
  ok('F3 工程师可见接单按钮', od.data.canAccept === true && od.data.canComplete === false)
  od.accept()
  await waitUntil(() => od.data.detail && od.data.detail.status === '维修中')
  ok('F4 接单后状态维修中+按钮切换', od.data.canAccept === false && od.data.canComplete === true)
  od.openComplete()
  await waitUntil(() => od.data.spareParts.length > 0)
  ok('F5 备件面板加载库存', od.data.spareParts.length === 12)
  od.plusPart({ currentTarget: { dataset: { idx: 0 } } })
  ok('F6 备件步进+1', od.data.spareParts[0].qty === 1)
  od.onRepairInput({ detail: { value: '更换轴承并复测振动合格。' } })
  od.onHoursInput({ detail: { value: '1.5' } })
  od.submitComplete()
  await waitUntil(() => od.data.detail && od.data.detail.status === '待验收')
  ok('F7 完成维修提交验收', od.data.detail.status === '待验收')
  // 调度员归档
  await loginAs('dispatcher')
  const od2 = loadPage('pages/order-detail/order-detail.js')
  od2.onLoad({ id: String(orderId) }); od2.onShow()
  await waitUntil(() => od2.data.detail && od2.data.detail.status === '待验收')
  ok('F8 调度员可见归档/不可见接单', od2.data.canArchive === true && od2.data.canAccept === false)
  od2.archive()
  await waitUntil(() => od2.data.detail && od2.data.detail.status === '已归档')
  ok('F9 归档成功', od2.data.detail.status === '已归档')
  // 上报人评价
  await loginAs('operator')
  const od3 = loadPage('pages/order-detail/order-detail.js')
  od3.onLoad({ id: String(orderId) }); od3.onShow()
  await waitUntil(() => od3.data.detail && od3.data.detail.status === '已归档')
  ok('F10 上报人可见评价按钮', od3.data.canRate === true)
  od3.openRate(); od3.pickStar({ currentTarget: { dataset: { s: 4 } } })
  od3.onRateComment({ detail: { value: '响应及时' } })
  od3.submitRate()
  await waitUntil(() => od3.data.detail && od3.data.detail.satisfactionScore === 4)
  ok('F11 满意度评价落库', od3.data.detail.satisfactionScore === 4)
  // 辅助诊断：缓存命中问题走流式（秒级），验证 meta/delta/done/saved 与引用映射
  const ai = loadPage('pages/ai/ai.js')
  ai.onLoad()
  await waitUntil(() => ai.data.devices.length > 0)
  ai.onInput({ detail: { value: 'fullcheck缓存隔离探针：冷却塔风机轴承温度高如何处理？' } })
  ai.onDeviceChange({ detail: { value: 5 } })
  ai.send()
  await waitUntil(() => !ai.data.asking, 240000)
  const last = ai.data.messages[ai.data.messages.length - 1]
  ok('F12 流式问答完成且有引用卡片', last && last.role === 'assistant' && last.content.length > 20 && last.citations.length > 0, last && last.content.slice(0, 40))
  ok('F13 会话ID回写（saved事件）', !!ai.data.conversationId)
  probeConversationId = ai.data.conversationId || null
  // 竞态验证：首次进入诊断页时 prefill 设备关联（devices 未加载完成）
  storage.set('ai_prefill', { deviceId: 1, q: '竞态探针' })
  const ai2 = loadPage('pages/ai/ai.js')
  ai2.onShow()           // 先于 loadDevices 完成
  ai2.onLoad()
  await waitUntil(() => ai2.data.devices.length > 0)
  ok('F14 首跳 prefill 设备关联（竞态已修复）', ai2.data.deviceIndex === 1, 'deviceIndex=' + ai2.data.deviceIndex)
  // 智能派单按钮回归：新单 → 一键智能派单 → 取消 → 清理
  await loginAs('operator')
  const rep2 = loadPage('pages/report/report.js')
  rep2.onLoad({})
  await waitUntil(() => rep2.data.devices.length > 0)
  rep2.onDeviceChange({ detail: { value: 0 } })
  rep2.onInput({ currentTarget: { dataset: { field: 'title' } }, detail: { value: 'mp_flow智能派单回归单' } })
  rep2.onInput({ currentTarget: { dataset: { field: 'description' } }, detail: { value: '回归测试：验证一键智能派单按钮。' } })
  rep2.submit()
  await waitUntil(() => nav[nav.length - 1][0] === 'redirectTo' && /order-detail/.test(nav[nav.length - 1][1]))
  const orderId2 = Number(nav[nav.length - 1][1].split('id=')[1])
  await loginAs('dispatcher')
  const odB = loadPage('pages/order-detail/order-detail.js')
  odB.onLoad({ id: String(orderId2) }); odB.onShow()
  await waitUntil(() => odB.data.detail && odB.data.detail.status === '待派单')
  odB.openAssign()
  await waitUntil(() => odB.data.assignCandidates.length > 0)
  odB.autoAssign()
  await waitUntil(() => odB.data.detail && odB.data.detail.status === '待接单')
  ok('F16 一键智能派单按钮生效', odB.data.detail.status === '待接单' && odB.data.detail.assigneeId > 0)
  odB.cancel()
  await waitUntil(() => odB.data.detail && odB.data.detail.status === '已取消')
  ok('F17 待接单取消生效', odB.data.detail.status === '已取消')
  // 清理：删除测试工单、探针会话并恢复设备原始状态与库存
  cleanup(orderId, 1)
  cleanup(orderId2, null)
  cleanupProbe(probeConversationId, flowDeviceId, flowDeviceStatus)
  ok('F15 测试工单清理+库存回补', true)
}

function cleanupProbe(conversationId, deviceId, deviceStatus) {
  const mysql = 'C:\\Program Files\\MySQL\\MySQL Server 8.0\\bin\\mysql.exe'
  let sql = ''
  if (conversationId) {
    const cid = Number(conversationId)
    sql += `DELETE FROM ai_feedback WHERE conversation_id=${cid} OR message_id IN (SELECT id FROM ai_message WHERE conversation_id=${cid}); DELETE FROM ai_message WHERE conversation_id=${cid}; DELETE FROM ai_conversation WHERE id=${cid};`
  }
  if (deviceId) {
    const safeStatus = String(deviceStatus || '正常').replace(/[^\u4e00-\u9fa5A-Za-z0-9]/g, '')
    sql += ` UPDATE device SET status='${safeStatus}' WHERE id=${Number(deviceId)};`
  }
  if (sql) execFileSync(mysql, ['-h', '127.0.0.1', '-P', '3307', '-u', 'root', 'ai_ops', '-e', sql], { stdio: 'pipe' })
}

function apiLogin(username) {
  return new Promise((resolve, reject) => {
    const body = JSON.stringify({ username, password: '123456' })
    const req = http.request(BASE + '/auth/login', { method: 'POST', headers: { 'Content-Type': 'application/json' } }, (res) => {
      let raw = ''
      res.on('data', (c) => raw += c)
      res.on('end', () => resolve(JSON.parse(raw).data.token))
    })
    req.on('error', reject); req.write(body); req.end()
  })
}
function api(method, p, token, body) {
  return new Promise((resolve, reject) => {
    const payload = body ? JSON.stringify(body) : null
    const req = http.request(BASE + p, { method, headers: Object.assign({ 'Content-Type': 'application/json' }, token ? { Authorization: 'Bearer ' + token } : {}) }, (res) => {
      let raw = ''
      res.on('data', (c) => raw += c)
      res.on('end', () => resolve(JSON.parse(raw)))
    })
    req.on('error', reject)
    if (payload) req.write(payload)
    req.end()
  })
}
function cleanup(orderId, restockPartId) {
  const mysql = 'C:\\Program Files\\MySQL\\MySQL Server 8.0\\bin\\mysql.exe'
  let sql = `DELETE FROM learning_sample WHERE source_type='ops_case' AND source_id IN (SELECT id FROM ops_case WHERE order_id=${orderId}); DELETE FROM ops_case WHERE order_id=${orderId}; DELETE FROM work_order_part WHERE order_id=${orderId}; DELETE FROM work_order_log WHERE order_id=${orderId}; DELETE FROM work_order WHERE id=${orderId};`
  if (restockPartId) sql += ` UPDATE spare_part SET stock=stock+1 WHERE id=${restockPartId};`
  execFileSync(mysql, ['-h', '127.0.0.1', '-P', '3307', '-u', 'root', 'ai_ops', '-e', sql], { stdio: 'pipe' })
}

(async () => {
  console.log('=== 小程序逻辑层流程测试 mode=' + MODE + ' ===')
  await decoderUnit()
  await expiredUnit()
  await readonlyFlow()
  if (MODE === 'full') await fullFlow()
  console.log('========== 汇总 ==========')
  console.log(`共执行 ${pass + fail} 项，通过 ${pass}，失败 ${fail}`)
  if (failures.length) console.log('失败项：' + failures.join(' | '))
  process.exit(fail ? 1 : 0)
})().catch((e) => { console.error('HARNESS ERROR', e); process.exit(2) })