<template>
  <div class="ai-page">
    <!-- 会话列表 -->
    <div class="panel conv-panel">
      <div class="conv-head">
        <h3 class="panel-title" style="margin: 0">会话记录</h3>
        <el-button size="small" type="primary" @click="newChat">+ 新对话</el-button>
      </div>
      <div class="conv-list">
        <div
          v-for="c in conversations"
          :key="c.id"
          class="conv-item"
          :class="{ active: c.id === currentConvId }"
          @click="openConv(c.id)"
        >
          <div class="conv-title">{{ c.title }}</div>
          <div class="conv-meta">
            <span>{{ c.updatedAt }}</span>
            <span class="conv-del" @click.stop="removeConv(c.id)">删除</span>
          </div>
        </div>
        <el-empty v-if="!conversations.length" description="暂无会话" :image-size="60" />
      </div>
    </div>

    <!-- 对话区 -->
    <div class="panel chat-panel">
      <div class="chat-status">
        <div>
          <b>AI 智能诊断助手</b>
          <span class="muted" style="margin-left: 10px" v-if="status">
            向量库：{{ status.vectorBackend }} · Embedding：{{ shortEmbedder }} · 切片 {{ status.chunks }} 个
            <template v-if="status.graph?.connected"> · 图谱：Neo4j {{ status.graph.nodes }} 节点 / {{ status.graph.relationships }} 关系</template>
            <template v-else> · 图谱：未连接（已降级）</template>
          </span>
        </div>
        <el-tag :type="status?.healthy ? 'success' : 'danger'" size="small">{{ status?.healthy ? 'AI 在线 · 本地推理' : 'AI 服务离线' }}</el-tag>
      </div>

      <div class="chat-body" ref="chatBody">
        <div v-if="!messages.length" class="empty-chat">
          <div class="empty-logo">AI</div>
          <h3>设备故障诊断 · 知识库问答</h3>
          <p class="muted">基于设备手册、点检规程与历史维修案例的知识图谱增强 RAG，回答附带引用来源，可结合设备实时运行参数分析。</p>
          <div class="suggest">
            <span class="suggest-chip" v-for="q in SUGGESTIONS" :key="q" @click="ask(q)">{{ q }}</span>
          </div>
        </div>

        <div v-for="(m, idx) in messages" :key="idx" class="msg" :class="m.role">
          <div class="msg-avatar">{{ m.role === 'user' ? '我' : 'AI' }}</div>
          <div class="msg-content">
            <div class="msg-bubble">
              <div v-if="m.role === 'assistant' && m.meta" class="msg-meta">
                <span v-if="m.meta.route">路由：{{ m.meta.route }}</span>
                <span v-if="m.meta.durationMs">耗时 {{ m.meta.durationMs }} ms</span>
                <span v-if="m.meta.cached">命中缓存</span>
              </div>
              <div v-if="m.meta?.rewritten && m.role === 'assistant'" class="rewritten">查询重写：{{ m.meta.rewritten }}</div>
              <div v-if="m.role === 'assistant' && m.meta?.trace?.length" class="agent-trace">
                <div class="trace-head">
                  <span class="trace-title">Agent 协作链路</span>
                  <span class="trace-mode">{{ m.meta.orchestration?.summary || '任务规划 → 查询重写 → 路由 → 混合检索 → 生成 → 反思 → 审计' }}</span>
                  <span class="trace-badges">
                    <span v-if="m.meta.orchestration?.reflection_triggered" class="trace-badge retry">触发反思回炉</span>
                    <span v-if="m.meta.orchestration?.fallback" class="trace-badge fallback">抽取式降级</span>
                    <span v-if="m.meta.orchestration?.needs_human_review" class="trace-badge warn">需人工复核</span>
                  </span>
                </div>
                <div class="trace-steps">
                  <div v-for="step in m.meta.trace" :key="step.seq" class="trace-step" :class="step.status">
                    <div class="trace-seq">{{ step.seq }}</div>
                    <div class="trace-body">
                      <div class="trace-line">
                        <b>{{ step.agent }}</b>
                        <span class="trace-action">{{ ACTION_LABELS[step.action] || step.action }}</span>
                        <span class="trace-status">{{ STEP_STATUS[step.status] || step.status }}</span>
                        <span v-if="step.round > 1" class="trace-round">第 {{ step.round }} 轮</span>
                        <span class="trace-ms">{{ step.duration_ms }} ms</span>
                      </div>
                      <div class="trace-summary">{{ step.summary }}</div>
                      <div v-if="step.decision" class="trace-decision">决策依据：{{ step.decision }}</div>
                    </div>
                  </div>
                </div>
              </div>
              <div class="msg-text">{{ m.content }}<span v-if="streamingActive && idx === messages.length - 1" class="type-cursor">▍</span></div>
              <div v-if="m.role === 'assistant' && m.meta?.graphFacts && m.meta.graphFacts.length" class="graph-facts">
                <div class="graph-title">知识图谱关联（Neo4j）</div>
                <div class="graph-list">
                  <span v-for="(g, gi) in m.meta.graphFacts" :key="gi" class="graph-chip">
                    {{ g.subject }} <i>—{{ g.relation }}→</i> {{ g.object }}
                  </span>
                </div>
              </div>
              <div v-if="m.role === 'assistant' && parseCitations(m).length" class="cites">
                <div class="cites-title">引用来源</div>
                <div v-for="(c, i) in parseCitations(m)" :key="i" class="cite">
                  <div class="cite-head">
                    <span class="cite-no">[{{ i + 1 }}]</span>
                    <b>{{ c.title || '知识片段' }}</b>
                    <span class="muted">· {{ c.sourceType || '知识库' }} · 切片 #{{ (c.chunkIndex ?? 0) + 1 }}<template v-if="c.hybridScore != null"> · 混合得分 {{ c.hybridScore }}</template><template v-if="c.graphBoost"> · 图谱加权 +{{ c.graphBoost }}</template></span>
                  </div>
                  <div class="cite-body">{{ (c.content || '').slice(0, 140) }}…</div>
                </div>
              </div>
            </div>
            <div v-if="m.role === 'assistant' && m.meta?.metrics && m.meta.metrics.length" class="metrics-line">
              <span class="muted">关联参数：</span>
              <el-tag v-for="mt in m.meta.metrics" :key="mt.metric_key || mt.metricKey" size="small" effect="plain" style="margin-right: 6px">
                {{ mt.metric_name || mt.metricName }} {{ mt.metric_value ?? mt.metricValue }}{{ mt.unit }}
              </el-tag>
            </div>
            <div v-if="m.role === 'assistant' && m.id" class="fb-line">
              <span class="muted">回答是否有帮助？</span>
              <el-button link size="small" type="success" :disabled="m.feedback?.action === '采纳'" @click="quickFeedback(m)">有帮助</el-button>
              <el-button link size="small" type="warning" @click="openFeedback(m, '纠正')">纠正回答</el-button>
              <el-button link size="small" type="danger" :disabled="m.feedback?.action === '无用'" @click="openFeedback(m, '无用')">无帮助</el-button>
              <span v-if="m.feedback" class="fb-state">已反馈：{{ m.feedback.action }}<template v-if="m.feedback.correctedAnswer">（已记录纠正内容）</template></span>
            </div>
          </div>
        </div>

        <div v-if="asking && !streamingActive" class="msg assistant">
          <div class="msg-avatar">AI</div>
          <div class="msg-bubble thinking">正在检索知识库并生成诊断建议<span class="dots">…</span></div>
        </div>
      </div>

      <div class="chat-input">
        <div class="input-top">
          <el-select v-model="deviceId" placeholder="关联设备（可选，可读取实时运行参数）" filterable clearable style="width: 320px" size="default">
            <el-option v-for="d in devices" :key="d.id" :label="`${d.name}（${d.deviceNo}）`" :value="d.id" />
          </el-select>
          <span class="muted">不选设备则仅基于知识库回答</span>
          <el-switch v-model="streamEnabled" active-text="流式打字机" size="small" style="margin-left: auto" />
        </div>
        <div class="input-row">
          <el-input
            v-model="question"
            type="textarea"
            :rows="2"
            resize="none"
            placeholder="描述故障现象或提问，例如：1号空压机排气温度超过 100℃ 是什么原因？"
            @keydown.enter.exact.prevent="ask()"
          />
          <el-button type="primary" size="large" :loading="asking" :disabled="!question.trim()" @click="ask()">发送</el-button>
        </div>
      </div>
    </div>

    <el-dialog v-model="fbVisible" :title="fbMode === '纠正' ? '纠正 AI 回答' : '反馈 AI 回答'" width="640px">
      <div class="fb-dialog-q muted">问题：{{ fbQuestion || '—' }}</div>
      <template v-if="fbMode === '纠正'">
        <div class="fb-dialog-tip">请直接修改为正确的处理结论或步骤。反馈会进入学习样本池，经审核采纳后用于本地模型离线再训练。</div>
        <el-input v-model="fbCorrected" type="textarea" :rows="7" placeholder="填写正确的处理结论或步骤" />
        <el-input v-model="fbNote" style="margin-top:10px" maxlength="200" placeholder="备注（可选），例如补充适用设备型号或注意事项" />
      </template>
      <template v-else>
        <div class="fb-dialog-tip">标记无帮助会记录为待改进反馈：若选择「知识库无依据」将进入拒答样本，其余原因进入待改进样本待人工完善。</div>
        <el-form label-width="88px" size="small">
          <el-form-item label="原因">
            <el-select v-model="fbReasonCode" style="width:220px">
              <el-option label="回答有误" value="回答有误" />
              <el-option label="知识库无依据" value="知识库无依据" />
              <el-option label="答非所问" value="答非所问" />
              <el-option label="其他" value="其他" />
            </el-select>
          </el-form-item>
          <el-form-item label="补充说明"><el-input v-model="fbNote" maxlength="200" placeholder="可选" /></el-form-item>
        </el-form>
      </template>
      <template #footer>
        <el-button @click="fbVisible = false">取消</el-button>
        <el-button type="primary" :loading="fbSaving" @click="submitFeedbackDialog">提交反馈</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { askAi, askAiStream, getAiConversations, getAiMessages, deleteAiConversation, getAiStatus, getAllDevices, submitAiFeedback } from '../api'

const route = useRoute()
const ACTION_LABELS = {
  plan: '任务规划', rewrite: '查询重写', route: '路由决策', hybrid_retrieve: '混合检索',
  llm_generate: '大模型生成', extractive_generate: '抽取式生成', validate: '反思校验',
  reflect_revise: '回炉修正', audit: '输出审计'
}
const STEP_STATUS = {
  done: '完成', retry: '触发回退', 'retry_done': '修正完成', kept: '保留原稿',
  fallback: '降级兜底', skipped: '跳过', degraded: '检索降级', warning: '需复核'
}
const SUGGESTIONS = [
  '1号空压机排气温度高是什么原因？',
  '空压机异响并伴随漏油应该怎么排查？',
  '数控车床主轴异常振动的处理步骤',
  '离心泵振动超标、轴承温度高如何检修？',
  '皮带输送机跑偏和打滑的原因及调整方法'
]

const conversations = ref([])
const currentConvId = ref(null)
const messages = ref([])
const question = ref('')
const deviceId = ref(null)
const workOrderId = ref(null)
const devices = ref([])
const asking = ref(false)
const streamingActive = ref(false)
const streamEnabled = ref(true)
const chatBody = ref()
const status = ref(null)

const fbVisible = ref(false)
const fbMode = ref('纠正')
const fbMessage = ref(null)
const fbQuestion = ref('')
const fbCorrected = ref('')
const fbReasonCode = ref('回答有误')
const fbNote = ref('')
const fbSaving = ref(false)

const shortEmbedder = computed(() => {
  const e = status.value?.embedder || ''
  return e.includes('m3e') ? 'm3e-base(768d)' : e || '-'
})

function parseCitations(m) {
  const raw = m.citations
  if (!raw) return []
  if (Array.isArray(raw)) return raw
  try {
    const arr = JSON.parse(raw)
    return Array.isArray(arr) ? arr : []
  } catch (e) {
    return []
  }
}

function scrollBottom() {
  nextTick(() => {
    if (chatBody.value) chatBody.value.scrollTop = chatBody.value.scrollHeight
  })
}

async function loadConversations() {
  try {
    conversations.value = await getAiConversations()
  } catch (e) { /* ignore */ }
}

async function openConv(id) {
  currentConvId.value = id
  // 打开历史会话时清除从工单页带入的关联工单，避免后续追问把历史会话错误挂到别的工单上
  workOrderId.value = null
  messages.value = []
  try {
    const list = await getAiMessages(id)
    messages.value = list.map((m) => ({
      role: m.role,
      id: m.id,
      content: m.content,
      citations: m.citations,
      feedback: m.feedback || null,
      meta: m.role === 'assistant' ? {
        rewritten: m.rewrittenQuery, route: m.route, durationMs: m.durationMs,
        trace: m.agentTrace || [], orchestration: m.orchestration || null
      } : null
    }))
    scrollBottom()
  } catch (e) { /* ignore */ }
}

function newChat() {
  currentConvId.value = null
  messages.value = []
  question.value = ''
  workOrderId.value = null
}

function findQuestion(m) {
  const idx = messages.value.indexOf(m)
  if (idx > 0) {
    for (let i = idx - 1; i >= 0; i--) {
      if (messages.value[i].role === 'user') return messages.value[i].content || ''
    }
  }
  return ''
}

async function quickFeedback(m) {
  if (!m.id) return
  try {
    const res = await submitAiFeedback(m.id, { action: '采纳' })
    m.feedback = res.feedback || { action: '采纳' }
    ElMessage.success('已记录反馈，可在「学习闭环」查看样本')
  } catch (e) { /* interceptor tips */ }
}

function openFeedback(m, mode) {
  fbMessage.value = m
  fbMode.value = mode
  fbQuestion.value = findQuestion(m)
  fbNote.value = ''
  fbCorrected.value = mode === '纠正' ? (m.content || '') : ''
  fbReasonCode.value = '回答有误'
  fbVisible.value = true
}

async function submitFeedbackDialog() {
  const m = fbMessage.value
  if (!m?.id) return
  const payload = { action: fbMode.value, note: fbNote.value || '' }
  if (fbMode.value === '纠正') {
    if (!fbCorrected.value.trim()) { ElMessage.warning('请填写正确的处理结论或步骤'); return }
    payload.correctedAnswer = fbCorrected.value.trim()
  } else {
    payload.reasonCode = fbReasonCode.value || '其他'
  }
  fbSaving.value = true
  try {
    const res = await submitAiFeedback(m.id, payload)
    m.feedback = res.feedback || payload
    fbVisible.value = false
    ElMessage.success(fbMode.value === '纠正' ? '纠正内容已记录，并进入待训练样本池' : '反馈已记录，并进入待训练样本池')
  } finally { fbSaving.value = false }
}

async function removeConv(id) {
  await ElMessageBox.confirm('确认删除该会话及全部消息？', '删除会话', { type: 'warning' })
  await deleteAiConversation(id)
  if (currentConvId.value === id) newChat()
  loadConversations()
}

async function ask(preset) {
  const text = (preset || question.value || '').trim()
  if (!text || asking.value) return
  if (preset) question.value = preset
  const q = question.value.trim()
  messages.value.push({ role: 'user', content: q, citations: [] })
  question.value = ''
  asking.value = true
  streamingActive.value = false
  scrollBottom()
  try {
    if (streamEnabled.value) {
      const assistant = {
        role: 'assistant',
        id: null,
        content: '',
        citations: [],
        feedback: null,
        meta: {}
      }
      let pushed = false
      let streamError = ''
      const ensurePushed = () => {
        if (!pushed) { messages.value.push(assistant); pushed = true }
      }
      try {
        await askAiStream(
          { question: q, deviceId: deviceId.value || null, conversationId: currentConvId.value, workOrderId: workOrderId.value || null },
          {
            onEvent(ev) {
              if (ev.type === 'meta') {
                ensurePushed()
                assistant.citations = ev.citations || []
                Object.assign(assistant.meta, {
                  rewritten: ev.rewritten_query,
                  route: Array.isArray(ev.route) ? ev.route.join(' → ') : ev.route,
                  metrics: ev.metrics || [],
                  graphFacts: ev.graph_facts || [],
                  graphDocs: ev.graph_docs || [],
                  trace: ev.agent_trace || [],
                  orchestration: ev.orchestration || null
                })
              } else if (ev.type === 'delta') {
                ensurePushed()
                streamingActive.value = true
                assistant.content += ev.delta || ''
                scrollBottom()
              } else if (ev.type === 'replace') {
                ensurePushed()
                assistant.content = ev.content || assistant.content
              } else if (ev.type === 'done') {
                ensurePushed()
                assistant.content = ev.answer || assistant.content
                assistant.citations = ev.citations || assistant.citations
                Object.assign(assistant.meta, {
                  durationMs: ev.duration_ms,
                  mode: ev.mode,
                  reflected: ev.reflected,
                  trace: ev.agent_trace || assistant.meta.trace || [],
                  orchestration: ev.orchestration || assistant.meta.orchestration || null
                })
              } else if (ev.type === 'saved') {
                assistant.id = ev.messageId || assistant.id
                currentConvId.value = ev.conversationId || currentConvId.value
                loadConversations()
              } else if (ev.type === 'error') {
                // 不立即中断读取：后端/上游可能随后降级并补发完整回答；等流结束后再决定是否回退普通问答
                streamError = ev.message || '流式生成失败'
              }
            }
          }
        )
        if (assistant.content) {
          if (streamError) ElMessage.warning('流式生成出现异常，已保留服务端返回的内容：' + streamError)
          return
        }
        // 若流结束仍无内容则回退非流式
        if (pushed) messages.value.pop()
        streamingActive.value = false
        throw new Error(streamError || 'empty-stream')
      } catch (streamErr) {
        // 已收到部分流内容时不再重复追加；尚未出字则自动回退非流式接口
        if (pushed && assistant.content) {
          assistant.meta.durationMs = assistant.meta.durationMs || '中断'
          if (streamErr && streamErr.message) ElMessage.warning('流式输出中断，已保留已生成内容')
          return
        }
        if (pushed && messages.value[messages.value.length - 1] === assistant) messages.value.pop()
        streamingActive.value = false
        if (streamErr && streamErr.message && !streamErr.message.includes('empty-stream') && !streamErr.message.includes('流式请求失败') && streamErr.message !== 'Failed to fetch') {
          ElMessage.warning('流式输出异常，已自动回退普通问答：' + streamErr.message)
        }
      }
    }
    const res = await askAi({ question: q, deviceId: deviceId.value || null, conversationId: currentConvId.value, workOrderId: workOrderId.value || null })
    messages.value.push({
      role: 'assistant',
      id: res.messageId || null,
      content: res.answer || '（无回答）',
      citations: res.citations || [],
      feedback: null,
      meta: {
        rewritten: res.rewritten_query,
        route: Array.isArray(res.route) ? res.route.join(' → ') : res.route,
        durationMs: res.duration_ms,
        cached: res.cached,
        metrics: res.metrics || [],
        graphFacts: res.graph_facts || [],
        graphDocs: res.graph_docs || [],
        trace: res.agent_trace || [],
        orchestration: res.orchestration || null
      }
    })
    currentConvId.value = res.conversationId
    loadConversations()
  } catch (e) {
    ElMessage.error(e && e.message ? 'AI 诊断失败：' + e.message : 'AI 诊断暂不可用：网络不稳定或本地 AI 服务未响应，请稍后重试（工单、台账等业务功能不受影响）')
    messages.value.pop()
    // 失败时把问题恢复到输入框，避免用户重新输入
    if (!question.value.trim()) question.value = q
  } finally {
    asking.value = false
    streamingActive.value = false
    scrollBottom()
  }
}

onMounted(async () => {
  try {
    status.value = await getAiStatus()
  } catch (e) { /* ignore */ }
  try {
    devices.value = await getAllDevices()
  } catch (e) { /* ignore */ }
  await loadConversations()
  if (route.query.deviceId) deviceId.value = Number(route.query.deviceId)
  if (route.query.orderId) workOrderId.value = Number(route.query.orderId)
  if (route.query.q) question.value = String(route.query.q)
})
</script>

<style scoped>
.ai-page { display: grid; grid-template-columns: 270px minmax(0, 1fr); gap: 14px; height: calc(100vh - 100px); }
.conv-panel { display: flex; flex-direction: column; padding: 16px 14px; overflow: hidden; }
.conv-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; }
.conv-list { flex: 1; overflow-y: auto; display: flex; flex-direction: column; gap: 6px; }
.conv-item { padding: 10px 10px; border-radius: 8px; cursor: pointer; border: 1px solid transparent; background: #faf7f2; }
.conv-item:hover { border-color: #e3c99c; }
.conv-item.active { background: #f6e9d6; border-color: #c99a4b; }
.conv-title { font-size: 13px; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.conv-meta { display: flex; justify-content: space-between; margin-top: 5px; font-size: 11px; color: #94887c; }
.conv-del { color: #c0392b; }
.chat-panel { display: flex; flex-direction: column; padding: 0; overflow: hidden; }
.chat-status { display: flex; justify-content: space-between; align-items: center; padding: 12px 18px; border-bottom: 1px solid #eadfd0; background: #fcfaf6; }
.chat-body { flex: 1; overflow-y: auto; padding: 18px 20px; display: flex; flex-direction: column; gap: 16px; }
.empty-chat { margin: auto; text-align: center; max-width: 620px; }
.empty-logo { width: 54px; height: 54px; border-radius: 14px; margin: 0 auto 12px; background: linear-gradient(135deg, #8c1d25, #c99a4b); color: #fff; font-weight: 800; font-size: 22px; display: flex; align-items: center; justify-content: center; }
.empty-chat h3 { margin: 0 0 8px; }
.suggest { display: flex; flex-wrap: wrap; gap: 8px; justify-content: center; margin-top: 16px; }
.suggest-chip { font-size: 12.5px; padding: 6px 12px; border-radius: 999px; background: #faf3e8; border: 1px solid #e3c99c; color: #7a5420; cursor: pointer; }
.suggest-chip:hover { background: #f3e2c6; }
.msg { display: flex; gap: 10px; align-items: flex-start; }
.msg.user { flex-direction: row-reverse; }
.msg-avatar { width: 34px; height: 34px; border-radius: 50%; flex-shrink: 0; display: flex; align-items: center; justify-content: center; font-size: 13px; font-weight: 700; color: #fff; background: #8c1d25; }
.msg.assistant .msg-avatar { background: linear-gradient(135deg, #3a5a8c, #5a7fb5); }
.msg-content { max-width: 82%; display: flex; flex-direction: column; gap: 6px; }
.msg.user .msg-content { align-items: flex-end; }
.msg-bubble { padding: 12px 15px; border-radius: 12px; background: #fff; border: 1px solid #eadfd0; box-shadow: 0 2px 8px rgba(60, 40, 20, 0.04); }
.msg.user .msg-bubble { background: #8c1d25; color: #fff; border-color: #8c1d25; border-top-right-radius: 2px; }
.msg.assistant .msg-bubble { border-top-left-radius: 2px; }
.msg-text { white-space: pre-wrap; line-height: 1.8; font-size: 13.5px; word-break: break-word; }
.msg-meta { font-size: 11px; color: #94887c; margin-bottom: 6px; display: flex; gap: 10px; flex-wrap: wrap; }
.rewritten { font-size: 11.5px; color: #3a5a8c; background: #eef3fa; border-radius: 6px; padding: 4px 8px; margin-bottom: 8px; }
.agent-trace { margin-bottom: 10px; border: 1px solid #d8e2f0; background: #f7faff; border-radius: 10px; padding: 9px 10px; }
.trace-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 8px; }
.trace-title { font-size: 12px; font-weight: 700; color: #2c466e; }
.trace-mode { font-size: 11px; color: #7387a3; flex: 1; min-width: 160px; }
.trace-badges { display: flex; gap: 4px; flex-wrap: wrap; }
.trace-badge { font-size: 10.5px; border-radius: 999px; padding: 1px 7px; }
.trace-badge.retry { background: #fff4e5; color: #b0741f; }
.trace-badge.fallback { background: #f0f0f0; color: #666; }
.trace-badge.warn { background: #fdecea; color: #c0392b; }
.trace-steps { display: flex; flex-direction: column; gap: 6px; }
.trace-step { display: flex; gap: 8px; align-items: flex-start; padding: 5px 6px; border-radius: 7px; background: #fff; border-left: 3px solid #c7d6ea; }
.trace-step.retry, .trace-step.warning { border-left-color: #e6a23c; background: #fffaf2; }
.trace-step.fallback, .trace-step.kept { border-left-color: #999; }
.trace-step.degraded { border-left-color: #d9534f; background: #fff7f5; }
.trace-seq { width: 18px; height: 18px; border-radius: 50%; background: #3a5a8c; color: #fff; font-size: 10.5px; display: flex; align-items: center; justify-content: center; flex-shrink: 0; margin-top: 1px; }
.trace-body { min-width: 0; flex: 1; }
.trace-line { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; font-size: 11.5px; color: #2b211b; }
.trace-action { color: #3a5a8c; background: #eef3fa; border-radius: 4px; padding: 0 5px; font-size: 10.5px; }
.trace-status { color: #6b5f54; font-size: 10.5px; }
.trace-round { color: #8c1d25; font-size: 10.5px; font-weight: 700; }
.trace-ms { margin-left: auto; color: #9a8f84; font-size: 10.5px; }
.trace-summary { font-size: 11.5px; color: #4d4239; margin-top: 2px; line-height: 1.5; word-break: break-word; }
.trace-decision { font-size: 11px; color: #7387a3; margin-top: 2px; line-height: 1.5; }
.cites { margin-top: 10px; border-top: 1px dashed #e2d6c5; padding-top: 10px; }
.cites-title { font-size: 12px; font-weight: 700; color: #5b141b; margin-bottom: 6px; }
.cite { background: #faf7f2; border-radius: 8px; padding: 7px 10px; margin-bottom: 6px; }
.cite-head { font-size: 12.5px; display: flex; gap: 5px; align-items: center; flex-wrap: wrap; }
.cite-no { color: #a9792f; font-weight: 700; }
.cite-body { font-size: 12px; color: #6b5f54; margin-top: 3px; line-height: 1.6; }
.metrics-line { font-size: 12px; display: flex; align-items: center; flex-wrap: wrap; gap: 4px; }
.fb-line { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; font-size: 12px; padding: 2px 2px 0; }
.fb-line .el-button { margin-left: 0; padding: 0 4px; }
.fb-state { font-size: 11.5px; color: #7d9a7f; margin-left: 4px; }
.fb-dialog-q { margin-bottom: 8px; line-height: 1.6; color: #5b4b3d; }
.fb-dialog-tip { font-size: 12px; color: #8a7d70; line-height: 1.6; margin-bottom: 10px; }
.graph-facts { margin-top: 10px; border-top: 1px dashed #e2d6c5; padding-top: 10px; }
.graph-title { font-size: 12px; font-weight: 700; color: #3a5a8c; margin-bottom: 6px; }
.graph-list { display: flex; flex-wrap: wrap; gap: 6px; }
.graph-chip { font-size: 11.5px; background: #eef3fa; border: 1px solid #c9d7ea; color: #2c466e; border-radius: 6px; padding: 3px 8px; }
.graph-chip i { font-style: normal; color: #8a9bb5; }
.thinking { color: #6b5f54; font-size: 13px; }
.type-cursor { color: #3a5a8c; animation: blink 0.9s infinite; font-weight: 700; }
@keyframes blink { 0%, 100% { opacity: 1; } 50% { opacity: 0.2; } }
.chat-input { border-top: 1px solid #eadfd0; padding: 12px 16px 14px; background: #fcfaf6; }
.input-top { display: flex; align-items: center; gap: 10px; margin-bottom: 8px; }
.input-row { display: flex; gap: 10px; align-items: stretch; }
.input-row :deep(.el-textarea__inner) { border-radius: 10px; font-size: 14px; }
.input-row .el-button { height: auto; min-width: 92px; }
@media (max-width: 1100px) { .ai-page { grid-template-columns: 1fr; height: auto; } .conv-panel { max-height: 220px; } .chat-panel { height: 72vh; } }
</style>