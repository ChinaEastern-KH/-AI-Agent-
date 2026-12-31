<template>
  <div class="page">
    <div class="hero">
      <div>
        <h2 class="hero-title">反馈学习闭环</h2>
        <p class="hero-sub">把 AI 回答反馈、风险处置反馈与已发布经验案例统一沉淀为待训练样本；审核采纳后离线导出 SFT / 拒答 / 风险校准 JSONL，再登记本地模型迭代版本、填写评测指标并人工发布或回滚。运行时参数保持稳定，模型迭代走可审计的离线闭环。</p>
      </div>
      <div class="hero-actions">
        <el-button v-if="canReview" @click="doSync">同步样本池</el-button>
        <el-button v-if="isAdmin" type="primary" @click="loadAll">刷新</el-button>
      </div>
    </div>

    <div class="stat-grid">
      <div class="stat-card">
        <div class="stat-label">已发布经验案例</div>
        <div class="stat-value">{{ overview.opsCases?.byStatus?.['已发布'] || 0 }}<span class="stat-unit">篇</span></div>
        <div class="stat-desc">共 {{ overview.opsCases?.total || 0 }} 篇，待审核 {{ overview.opsCases?.byStatus?.['待审核'] || 0 }} 篇</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">AI 回答反馈</div>
        <div class="stat-value">{{ overview.aiFeedback?.total || 0 }}<span class="stat-unit">条</span></div>
        <div class="stat-desc">采纳 {{ overview.aiFeedback?.adopted || 0 }} · 纠正 {{ overview.aiFeedback?.corrected || 0 }} · 无用 {{ overview.aiFeedback?.useless || 0 }} · 有效率 {{ overview.aiFeedback?.usefulRate ?? 0 }}%</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">待审核样本</div>
        <div class="stat-value" style="color:#b0741f">{{ overview.samples?.pending || 0 }}<span class="stat-unit">条</span></div>
        <div class="stat-desc">已采纳 {{ overview.samples?.approved || 0 }} · 已驳回 {{ overview.samples?.rejected || 0 }} · 已导出 {{ overview.samples?.exported || 0 }}</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">风险处置反馈</div>
        <div class="stat-value">{{ overview.riskFeedback?.total || 0 }}<span class="stat-unit">条</span></div>
        <div class="stat-desc">误报 {{ overview.riskFeedback?.falsePositive || 0 }} 条 · 误报率 {{ overview.riskFeedback?.falsePositiveRate ?? 0 }}%</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">当前生效模型版本</div>
        <div class="stat-value" style="font-size:20px;padding-top:5px">{{ overview.activeIteration?.version || '未发布' }}</div>
        <div class="stat-desc">{{ overview.activeIteration ? (overview.activeIteration.name + ' · ' + (overview.activeIteration.activatedAt || '')) : '登记迭代版本并评测后可发布' }}</div>
      </div>
    </div>

    <div class="panel" style="margin-top:16px">
      <el-tabs v-model="activeTab">
        <el-tab-pane label="待训练样本池" name="samples">
          <div class="toolbar">
            <el-select v-model="sampleQuery.sampleType" placeholder="全部类型" clearable style="width:130px" @change="loadSamples(1)">
              <el-option label="SFT 问答" value="sft" />
              <el-option label="拒答样本" value="refusal" />
              <el-option label="风险校准" value="risk" />
              <el-option label="待改进" value="negative" />
            </el-select>
            <el-select v-model="sampleQuery.status" placeholder="全部状态" clearable style="width:120px" @change="loadSamples(1)">
              <el-option label="待审核" value="待审核" />
              <el-option label="已采纳" value="已采纳" />
              <el-option label="已驳回" value="已驳回" />
            </el-select>
            <el-input v-model="sampleQuery.keyword" placeholder="搜索问题 / 答案 / 来源" clearable style="width:260px" @keyup.enter="loadSamples(1)" />
            <el-button type="primary" @click="loadSamples(1)">查询</el-button>
          </div>
          <div class="muted" style="margin-bottom:8px;font-size:12px">样本来源：AI 回答点踩/纠正、风险提醒处理/忽略、已发布经验案例自动回流。只有已采纳的 sft / refusal / risk 样本会进入离线导出。</div>
          <el-table :data="samples" v-loading="sampleLoading" size="small" border empty-text="暂无样本，可在 AI 诊断页反馈回答或处理风险提醒后同步">
            <el-table-column prop="id" label="ID" width="60" />
            <el-table-column label="来源" width="120">
              <template #default="{ row }">{{ sourceLabel(row.sourceType) }} #{{ row.sourceId }}</template>
            </el-table-column>
            <el-table-column label="类型" width="94">
              <template #default="{ row }"><el-tag size="small" :type="sampleTypeTag(row.sampleType)" effect="plain">{{ sampleTypeLabel(row.sampleType) }}</el-tag></template>
            </el-table-column>
            <el-table-column prop="question" label="问题" min-width="220" show-overflow-tooltip />
            <el-table-column prop="answer" label="答案 / 标签内容" min-width="240" show-overflow-tooltip />
            <el-table-column prop="label" label="标签" width="110" show-overflow-tooltip />
            <el-table-column label="状态" width="86">
              <template #default="{ row }"><el-tag size="small" :type="sampleStatusTag(row.status)" effect="plain">{{ row.status }}</el-tag></template>
            </el-table-column>
            <el-table-column label="导出批次" width="150">
              <template #default="{ row }">{{ row.exportBatch || '—' }}</template>
            </el-table-column>
            <el-table-column v-if="canReview" label="操作" width="170" fixed="right">
              <template #default="{ row }">
                <el-button link type="primary" @click="openSampleEdit(row)">编辑</el-button>
                <el-button link type="success" @click="doApproveSample(row)">采纳</el-button>
                <el-button link type="danger" @click="doRejectSample(row)">驳回</el-button>
              </template>
            </el-table-column>
          </el-table>
          <div class="pager">
            <el-pagination background layout="total, prev, pager, next" :total="sampleTotal" :page-size="sampleQuery.size" :current-page="sampleQuery.page" @current-change="loadSamples" />
          </div>
        </el-tab-pane>

        <el-tab-pane label="模型迭代与发布" name="iterations">
          <div class="toolbar">
            <div class="muted" style="font-size:12px;flex:1">流程：导出训练样本 → 离线 LoRA/补训与评测 → 在此登记版本与评测指标 → 标记「待发布」→ 管理员确认发布或回滚。实际权重切换按版本记录的模型路径离线部署，系统保留完整版本台账。</div>
            <el-button v-if="isAdmin" type="primary" @click="openIterationCreate">登记新版本</el-button>
            <el-button v-if="isAdmin" :loading="exporting" @click="doExport">导出训练样本</el-button>
          </div>
          <el-table :data="iterations" v-loading="iterLoading" size="small" border empty-text="暂无模型迭代版本；离线训练完成后在此登记版本与评测指标">
            <el-table-column prop="version" label="版本号" width="160" />
            <el-table-column prop="name" label="名称" min-width="160" show-overflow-tooltip />
            <el-table-column prop="baseModel" label="基座模型" width="160" show-overflow-tooltip />
            <el-table-column prop="sampleCount" label="样本数" width="76" />
            <el-table-column label="评测指标" min-width="220" show-overflow-tooltip>
              <template #default="{ row }">{{ metricsSummary(row.metricsJson) }}</template>
            </el-table-column>
            <el-table-column label="状态" width="90">
              <template #default="{ row }">
                <el-tag size="small" :type="iterationTag(row.status)" effect="plain">{{ row.status }}</el-tag>
                <el-tag v-if="row.isActive === 1" size="small" type="success" style="margin-left:4px">生效中</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="发布 / 激活" width="165">
              <template #default="{ row }">
                <div>{{ row.activatedAt || row.publishedAt || '—' }}</div>
                <div v-if="row.publisherName" class="muted" style="font-size:11px">{{ row.publisherName }}</div>
              </template>
            </el-table-column>
            <el-table-column v-if="isAdmin" label="操作" width="210" fixed="right">
              <template #default="{ row }">
                <el-button v-if="row.isActive !== 1 && row.status !== '已停用'" link type="primary" @click="openIterationEdit(row)">编辑评测</el-button>
                <el-button v-if="row.status === '待发布'" link type="success" @click="doPublish(row)">发布</el-button>
                <el-button v-if="row.isActive !== 1 && row.publishedAt" link type="warning" @click="doRollback(row)">回滚到此版本</el-button>
              </template>
            </el-table-column>
          </el-table>
          <div class="export-history" v-if="isAdmin">
            <div class="sec-title">最近导出文件 <span class="muted" style="font-weight:400">（离线训练目录）</span></div>
            <el-table :data="exports" size="small" border empty-text="尚未导出训练样本">
              <el-table-column prop="fileName" label="文件名" min-width="260" />
              <el-table-column label="大小" width="100">
                <template #default="{ row }">{{ fmtSize(row.size) }}</template>
              </el-table-column>
              <el-table-column prop="modifiedAt" label="导出时间" width="165" />
              <el-table-column label="操作" width="100">
                <template #default="{ row }"><el-button link type="primary" @click="doDownload(row.fileName)">下载</el-button></template>
              </el-table-column>
            </el-table>
          </div>
        </el-tab-pane>

        <el-tab-pane label="反馈记录" name="feedbacks">
          <div class="muted" style="margin-bottom:8px;font-size:12px">AI 回答页的「有帮助 / 纠正回答 / 无帮助」以及风险提醒处置反馈都会记录在此，并自动进入样本池。</div>
          <el-table :data="feedbacks" v-loading="fbLoading" size="small" border empty-text="暂无 AI 回答反馈">
            <el-table-column prop="id" label="ID" width="60" />
            <el-table-column prop="userName" label="反馈人" width="90" />
            <el-table-column label="反馈" width="88">
              <template #default="{ row }"><el-tag size="small" :type="fbTag(row.action)" effect="plain">{{ row.action }}</el-tag></template>
            </el-table-column>
            <el-table-column prop="question" label="提问" min-width="180" show-overflow-tooltip />
            <el-table-column label="原回答 / 纠正内容" min-width="260" show-overflow-tooltip>
              <template #default="{ row }">{{ row.action === '纠正' ? row.correctedAnswer : row.answer }}</template>
            </el-table-column>
            <el-table-column prop="reasonCode" label="原因" width="110" />
            <el-table-column prop="createdAt" label="反馈时间" width="155" />
          </el-table>
        </el-tab-pane>
      </el-tabs>
    </div>

    <el-dialog v-model="sampleEditVisible" title="编辑训练样本" width="700px">
      <el-form label-width="92px" size="small">
        <el-form-item label="样本类型">
          <el-select v-model="sampleForm.sampleType" style="width:180px">
            <el-option label="SFT 问答" value="sft" />
            <el-option label="拒答样本" value="refusal" />
            <el-option label="风险校准" value="risk" />
            <el-option label="待改进" value="negative" />
          </el-select>
          <span class="muted" style="margin-left:10px;font-size:12px">导出仅支持 sft / refusal / risk；negative 需先改为可导出类型并补全答案</span>
        </el-form-item>
        <el-form-item label="问题"><el-input v-model="sampleForm.question" type="textarea" :rows="3" /></el-form-item>
        <el-form-item label="答案"><el-input v-model="sampleForm.answer" type="textarea" :rows="8" /></el-form-item>
        <el-form-item label="标签"><el-input v-model="sampleForm.label" maxlength="40" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="sampleEditVisible = false">取消</el-button>
        <el-button type="primary" :loading="sampleSaving" @click="saveSampleEdit">保存并进入待审核</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="iterVisible" :title="iterForm.id ? '编辑模型迭代版本' : '登记模型迭代版本'" width="700px">
      <el-form label-width="104px" size="small">
        <el-form-item label="版本号">
          <el-input v-model="iterForm.version" :disabled="!!iterForm.id" maxlength="60" placeholder="留空自动生成，如 v20261231-01" />
        </el-form-item>
        <el-form-item label="版本名称"><el-input v-model="iterForm.name" maxlength="120" placeholder="如：Qwen2.5-3B 反馈补训 r4" /></el-form-item>
        <el-form-item label="模型类型">
          <el-select v-model="iterForm.modelType" style="width:160px">
            <el-option label="LLM 生成模型" value="LLM" />
            <el-option label="Embedding 向量模型" value="Embedding" />
            <el-option label="Risk 风险模型" value="Risk" />
          </el-select>
        </el-form-item>
        <el-form-item label="基座模型"><el-input v-model="iterForm.baseModel" maxlength="120" placeholder="如 qwen2.5-3b-instruct" /></el-form-item>
        <el-form-item label="模型路径"><el-input v-model="iterForm.modelPath" maxlength="255" placeholder="如 ai-service/models/tuned3b-r4.gguf" /></el-form-item>
        <el-form-item label="样本数量"><el-input-number v-model="iterForm.sampleCount" :min="0" :step="1" /></el-form-item>
        <el-form-item label="评测指标 JSON"><el-input v-model="iterForm.metricsJson" type="textarea" :rows="5" placeholder='{"accuracy":0.86,"f1":0.84,"refusalRate":1.0,"note":"本地 20 题复评"}' /></el-form-item>
        <el-form-item label="训练备注"><el-input v-model="iterForm.notes" type="textarea" :rows="2" placeholder="数据批次、超参、训练耗时等" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="iterVisible = false">取消</el-button>
        <el-button :loading="iterSaving" @click="saveIteration(false)">保存草稿</el-button>
        <el-button type="primary" :loading="iterSaving" @click="saveIteration(true)">保存并标记待发布</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="exportVisible" title="训练样本导出完成" width="740px">
      <template v-if="exportResult">
        <p style="margin:0 0 8px">批次：<b>{{ exportResult.batchId }}</b> · 共导出 <b>{{ exportResult.total }}</b> 条 · 导出时间 {{ exportResult.exportedAt }}</p>
        <p class="muted" style="font-size:12px;word-break:break-all">目录：{{ exportResult.dir }}</p>
        <el-table :data="exportResult.files || []" size="small" border>
          <el-table-column prop="type" label="类型" width="100" />
          <el-table-column prop="fileName" label="文件名" min-width="250" />
          <el-table-column prop="count" label="条数" width="80" />
          <el-table-column prop="path" label="服务器路径" min-width="240" show-overflow-tooltip />
        </el-table>
        <p class="muted" style="font-size:12px;margin-top:10px">下一步：将导出的 JSONL 合并进本地 SFT/拒答/风险校准数据，按离线脚本完成再训练与评测后在「模型迭代与发布」登记版本。</p>
      </template>
      <template #footer><el-button type="primary" @click="exportVisible = false">知道了</el-button></template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useUserStore } from '../stores/user'
import {
  getLearningOverview, getLearningSamples, updateLearningSample, approveLearningSample, rejectLearningSample,
  syncLearningSamples, exportLearningSamples, getLearningExports, downloadLearningExport,
  getLearningIterations, createLearningIteration, updateLearningIteration, publishLearningIteration, rollbackLearningIteration,
  getLearningFeedbacks
} from '../api'

const store = useUserStore()
const isAdmin = computed(() => store.hasRole('ADMIN'))
const canReview = computed(() => store.hasRole('ADMIN', 'DISPATCHER'))

const activeTab = ref('samples')
const overview = ref({ aiFeedback: {}, samples: {}, riskFeedback: {}, opsCases: { byStatus: {} }, activeIteration: null })
const samples = ref([])
const sampleTotal = ref(0)
const sampleLoading = ref(false)
const sampleQuery = reactive({ sampleType: '', status: '', keyword: '', page: 1, size: 10 })
const sampleEditVisible = ref(false)
const sampleSaving = ref(false)
const sampleForm = reactive({ id: null, sampleType: 'sft', question: '', answer: '', label: '' })

const iterations = ref([])
const iterLoading = ref(false)
const iterVisible = ref(false)
const iterSaving = ref(false)
const iterForm = reactive({ id: null, version: '', name: '', modelType: 'LLM', baseModel: '', modelPath: '', sampleCount: 0, metricsJson: '{}', notes: '' })

const feedbacks = ref([])
const fbLoading = ref(false)
const exports = ref([])
const exporting = ref(false)
const exportVisible = ref(false)
const exportResult = ref(null)

function sourceLabel(s) {
  return { ai_feedback: 'AI 回答反馈', risk_feedback: '风险处置反馈', ops_case: '已发布经验案例' }[s] || s
}
function sampleTypeLabel(t) {
  return { sft: 'SFT 问答', refusal: '拒答样本', risk: '风险校准', negative: '待改进' }[t] || t
}
function sampleTypeTag(t) {
  return { sft: 'success', refusal: 'warning', risk: 'info', negative: 'danger' }[t] || 'info'
}
function sampleStatusTag(s) {
  return { 已采纳: 'success', 已驳回: 'danger', 待审核: 'warning' }[s] || 'info'
}
function iterationTag(s) {
  return { 已发布: 'success', 待发布: 'warning', 评测中: 'primary', 已停用: 'info', 草稿: '' }[s] || 'info'
}
function fbTag(a) {
  return { 采纳: 'success', 纠正: 'warning', 无用: 'danger' }[a] || 'info'
}
function metricsSummary(raw) {
  if (!raw || raw === '{}') return '未填写'
  try {
    const obj = JSON.parse(raw)
    const keys = Object.keys(obj).slice(0, 4)
    if (!keys.length) return '未填写'
    return keys.map((k) => `${k}: ${obj[k]}`).join(' · ')
  } catch (e) { return raw }
}
function fmtSize(n) {
  if (n == null) return '—'
  if (n < 1024) return n + ' B'
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB'
  return (n / 1024 / 1024).toFixed(2) + ' MB'
}

async function loadOverview() {
  try {
    const ov = await getLearningOverview()
    overview.value = ov || overview.value
  } catch (e) { /* ignore */ }
}
async function loadSamples(p) {
  if (p) sampleQuery.page = p
  sampleLoading.value = true
  try {
    const params = { page: sampleQuery.page, size: sampleQuery.size }
    if (sampleQuery.sampleType) params.sampleType = sampleQuery.sampleType
    if (sampleQuery.status) params.status = sampleQuery.status
    if (sampleQuery.keyword.trim()) params.keyword = sampleQuery.keyword.trim()
    const data = await getLearningSamples(params)
    samples.value = data.records || []
    sampleTotal.value = data.total || 0
  } finally { sampleLoading.value = false }
}
async function loadIterations() {
  iterLoading.value = true
  try { iterations.value = await getLearningIterations() || [] } catch (e) { /* ignore */ } finally { iterLoading.value = false }
}
async function loadExports() {
  if (!isAdmin.value) return
  try { exports.value = await getLearningExports() || [] } catch (e) { /* ignore */ }
}
async function loadFeedbacks() {
  fbLoading.value = true
  try { feedbacks.value = await getLearningFeedbacks({ limit: 30 }) || [] } catch (e) { /* ignore */ } finally { fbLoading.value = false }
}
async function loadAll() {
  await Promise.all([loadOverview(), loadSamples(), loadIterations(), loadFeedbacks(), loadExports()])
}

async function doSync() {
  const r = await syncLearningSamples()
  ElMessage.success(`样本池已同步：新增风险样本 ${r.riskAdded || 0} 条、AI 反馈样本 ${r.aiAdded || 0} 条、经验案例样本 ${r.caseAdded || 0} 条`)
  await loadAll()
}

function openSampleEdit(row) {
  Object.assign(sampleForm, { id: row.id, sampleType: row.sampleType || 'sft', question: row.question || '', answer: row.answer || '', label: row.label || '' })
  sampleEditVisible.value = true
}
async function saveSampleEdit() {
  if (!sampleForm.question.trim()) { ElMessage.warning('请填写样本问题'); return }
  sampleSaving.value = true
  try {
    await updateLearningSample(sampleForm.id, { sampleType: sampleForm.sampleType, question: sampleForm.question, answer: sampleForm.answer, label: sampleForm.label })
    ElMessage.success('样本已保存并重新进入待审核')
    sampleEditVisible.value = false
    await Promise.all([loadSamples(sampleQuery.page), loadOverview()])
  } finally { sampleSaving.value = false }
}
async function doApproveSample(row) {
  if (row.sampleType === 'negative') {
    ElMessage.warning('待改进样本请先编辑为 SFT / 拒答 / 风险校准并补全答案后再采纳')
    return
  }
  await approveLearningSample(row.id, { note: '审核通过，可导出为训练样本' })
  ElMessage.success('样本已采纳，可在导出训练样本时一并生成离线 JSONL')
  await Promise.all([loadSamples(sampleQuery.page), loadOverview()])
}
async function doRejectSample(row) {
  let note = ''
  try {
    const res = await ElMessageBox.prompt('请填写驳回原因（可留空）：', `驳回样本 #${row.id}`, { confirmButtonText: '确认驳回', cancelButtonText: '取消', inputValue: '' })
    note = res.value || ''
  } catch (e) { return }
  await rejectLearningSample(row.id, { note })
  ElMessage.success('样本已驳回')
  await Promise.all([loadSamples(sampleQuery.page), loadOverview()])
}

function openIterationCreate() {
  Object.assign(iterForm, { id: null, version: '', name: '', modelType: 'LLM', baseModel: 'qwen2.5-3b-instruct', modelPath: '', sampleCount: 0, metricsJson: '{}', notes: '' })
  iterVisible.value = true
}
function openIterationEdit(row) {
  Object.assign(iterForm, {
    id: row.id, version: row.version || '', name: row.name || '', modelType: row.modelType || 'LLM',
    baseModel: row.baseModel || '', modelPath: row.modelPath || '', sampleCount: Number(row.sampleCount || 0),
    metricsJson: row.metricsJson || '{}', notes: row.notes || ''
  })
  iterVisible.value = true
}
async function saveIteration(submitReady) {
  let payload = {
    version: iterForm.version.trim(), name: iterForm.name.trim(), modelType: iterForm.modelType,
    baseModel: iterForm.baseModel.trim(), modelPath: iterForm.modelPath.trim(), sampleCount: Number(iterForm.sampleCount || 0),
    metricsJson: iterForm.metricsJson.trim() || '{}', notes: iterForm.notes.trim()
  }
  if (submitReady) {
    if (!payload.name) { ElMessage.warning('请填写版本名称'); return }
    if (!payload.sampleCount || payload.sampleCount <= 0) { ElMessage.warning('标记待发布前请填写样本数量'); return }
    try {
      const obj = JSON.parse(payload.metricsJson || '{}')
      if (!obj || typeof obj !== 'object' || Array.isArray(obj) || Object.keys(obj).length === 0) {
        ElMessage.warning('标记待发布前请填写非空的评测指标 JSON 对象'); return
      }
    } catch (e) { ElMessage.warning('评测指标 JSON 格式不正确'); return }
    payload = { ...payload, status: '待发布' }
  }
  iterSaving.value = true
  try {
    if (iterForm.id) await updateLearningIteration(iterForm.id, payload)
    else await createLearningIteration(payload)
    ElMessage.success(submitReady ? '版本已保存并标记为待发布，管理员可确认发布' : '模型迭代版本已保存')
    iterVisible.value = false
    await Promise.all([loadIterations(), loadOverview()])
  } finally { iterSaving.value = false }
}
async function doPublish(row) {
  try {
    await ElMessageBox.confirm(`确认发布版本「${row.version}」为当前生效版本？原生效版本将转为历史版本，可随时回滚。`, '发布模型版本', { confirmButtonText: '确认发布', cancelButtonText: '取消', type: 'warning' })
  } catch (e) { return }
  await publishLearningIteration(row.id, { note: '评测通过，人工确认发布' })
  ElMessage.success(`版本 ${row.version} 已发布为当前生效版本`)
  await Promise.all([loadIterations(), loadOverview()])
}
async function doRollback(row) {
  try {
    await ElMessageBox.confirm(`确认回滚到版本「${row.version}」？当前生效版本将转为历史版本。`, '回滚模型版本', { confirmButtonText: '确认回滚', cancelButtonText: '取消', type: 'warning' })
  } catch (e) { return }
  await rollbackLearningIteration(row.id, { note: '人工回滚至该历史版本' })
  ElMessage.success(`已回滚至版本 ${row.version}`)
  await Promise.all([loadIterations(), loadOverview()])
}

async function doExport() {
  try {
    await ElMessageBox.confirm('将已采纳的 SFT、拒答、风险校准样本导出为 JSONL 到离线训练目录？导出后可下载并交由本地再训练脚本使用。', '导出训练样本', { confirmButtonText: '确认导出', cancelButtonText: '取消' })
  } catch (e) { return }
  exporting.value = true
  try {
    const res = await exportLearningSamples({ sampleTypes: ['sft', 'refusal', 'risk'] })
    exportResult.value = res
    exportVisible.value = true
    ElMessage.success(`已导出 ${res.total} 条样本`)
    await Promise.all([loadExports(), loadSamples(sampleQuery.page), loadOverview()])
  } finally { exporting.value = false }
}
async function doDownload(fileName) {
  try {
    const blob = await downloadLearningExport(fileName)
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = fileName
    a.click()
    URL.revokeObjectURL(url)
  } catch (e) { /* interceptor tips */ }
}

onMounted(loadAll)
</script>

<style scoped>
.hero {
  display: flex; justify-content: space-between; align-items: center; gap: 16px; flex-wrap: wrap;
  background: linear-gradient(110deg, #5b141b 0%, #8c1d25 55%, #a9792f 130%);
  color: #fff; border-radius: 14px; padding: 22px 26px;
  box-shadow: 0 8px 24px rgba(91, 20, 27, 0.25);
}
.hero-title { margin: 0; font-size: 21px; letter-spacing: 1px; }
.hero-sub { margin: 8px 0 0; font-size: 13px; color: #f1e0cf; max-width: 940px; line-height: 1.7; }
.hero-actions { display: flex; gap: 10px; }
.hero-actions .el-button--primary { background: #fff; color: #8c1d25; border-color: #fff; }
.hero-actions .el-button--primary:hover { background: #f7ead9; border-color: #f7ead9; color: #8c1d25; }
.hero-actions .el-button:not(.el-button--primary) { background: rgba(255, 255, 255, 0.12); border-color: rgba(255, 255, 255, 0.4); color: #fff; }
.stat-grid { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 14px; margin-top: 16px; }
.stat-card { background: #fff; border-radius: 12px; padding: 16px 18px; border: 1px solid rgba(218, 207, 195, 0.6); box-shadow: 0 2px 10px rgba(60, 40, 20, 0.05); }
.stat-label { font-size: 12.5px; color: var(--cup-muted); }
.stat-value { font-size: 28px; font-weight: 800; margin: 6px 0 4px; line-height: 1.1; }
.stat-unit { font-size: 13px; font-weight: 500; margin-left: 4px; color: var(--cup-muted); }
.stat-desc { font-size: 11.5px; color: #94887c; line-height: 1.5; }
@media (max-width: 1200px) { .stat-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); } }
.export-history { margin-top: 18px; border-top: 1px solid #eee3d5; padding-top: 12px; }
.sec-title { font-size: 14px; font-weight: 700; color: #3d342c; margin-bottom: 8px; }
</style>
