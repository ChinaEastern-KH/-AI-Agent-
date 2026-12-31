<template>
  <div class="page">
    <div class="hero">
      <div>
        <h2 class="hero-title">预警中心</h2>
        <p class="hero-sub">规则引擎启动时评估一次、之后每 60 秒自动评估：指标阈值 + 维保逾期 + 累计运行时长 + 近30天故障频率；同一设备同一规则只保留一条未处理预警</p>
      </div>
      <div class="hero-actions">
        <el-button v-if="canEvaluate" type="primary" :loading="evaluating" @click="doEvaluate">立即评估</el-button>
        <el-button @click="reloadAll">刷新</el-button>
      </div>
    </div>

    <div class="stat-grid">
      <div class="stat-card" v-for="s in statCards" :key="s.label">
        <div class="stat-label">{{ s.label }}</div>
        <div class="stat-value" :style="{ color: s.color }">{{ s.value }}<span class="stat-unit">{{ s.unit }}</span></div>
        <div class="stat-desc">{{ s.desc }}</div>
      </div>
    </div>

    <div class="panel">
      <h3 class="panel-title">预警记录</h3>
      <div class="toolbar">
        <el-select v-model="query.status" placeholder="处理状态" clearable style="width: 130px" @change="load(1)">
          <el-option v-for="s in ['未处理', '已处理', '已忽略']" :key="s" :label="s" :value="s" />
        </el-select>
        <el-select v-model="query.level" placeholder="预警级别" clearable style="width: 120px" @change="load(1)">
          <el-option label="严重" value="严重" />
          <el-option label="警告" value="警告" />
        </el-select>
        <el-input
          v-model="query.keyword"
          placeholder="搜索预警编号 / 设备 / 规则 / 内容"
          clearable
          style="width: 260px"
          @keyup.enter="load(1)"
          @clear="load(1)"
        />
        <el-button type="primary" @click="load(1)">查询</el-button>
      </div>

      <el-table :data="rows" v-loading="loading" stripe :empty-text="emptyText">
        <el-table-column prop="alertNo" label="预警编号" width="140" />
        <el-table-column prop="deviceName" label="设备" width="124" show-overflow-tooltip />
        <el-table-column prop="ruleName" label="规则" width="140" show-overflow-tooltip />
        <el-table-column label="触发值 / 阈值" width="150">
          <template #default="{ row }">
            <b>{{ row.metricValue ?? '-' }}{{ row.unit || '' }}</b>
            <span class="muted"> / {{ row.threshold ?? '-' }}{{ row.unit || '' }}</span>
          </template>
        </el-table-column>
        <el-table-column label="级别" width="80">
          <template #default="{ row }">
            <el-tag size="small" :type="row.level === '严重' ? 'danger' : 'warning'" effect="dark">{{ row.level }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="88">
          <template #default="{ row }">
            <el-tag size="small" :type="row.status === '未处理' ? 'danger' : row.status === '已处理' ? 'success' : 'info'" effect="plain">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="message" label="预警内容" min-width="240" show-overflow-tooltip />
        <el-table-column prop="triggeredAt" label="触发时间" width="160" />
        <el-table-column label="操作" width="132" fixed="right">
          <template #default="{ row }">
            <template v-if="row.status === '未处理'">
              <el-button v-if="canHandle" link type="primary" @click="doHandle(row, false)">处理</el-button>
              <el-button v-if="canIgnore" link type="warning" @click="doHandle(row, true)">忽略</el-button>
            </template>
            <span v-else class="muted">{{ row.handlerName || '—' }}<template v-if="row.handledAt"> · {{ (row.handledAt || '').slice(5, 16) }}</template></span>
          </template>
        </el-table-column>
      </el-table>

      <div class="pagination-wrap">
        <el-pagination
          background
          layout="total, prev, pager, next"
          :total="total"
          :current-page="query.page"
          :page-size="query.size"
          @current-change="(p) => load(p)"
        />
      </div>
    </div>

    <div class="panel">
      <h3 class="panel-title">预警规则<span class="muted" style="font-weight: 400">（共 {{ rules.length }} 条，启用 {{ enabledCount }} 条；指标规则按设备最新读数判定，维保逾期按天判定）</span></h3>
      <el-table :data="rules" size="small" stripe>
        <el-table-column prop="ruleName" label="规则名称" width="150" />
        <el-table-column prop="ruleCode" label="规则编码" width="160" />
        <el-table-column label="判定条件" width="170">
          <template #default="{ row }">
            <template v-if="row.ruleType === 'maintenance'">维保逾期天数 {{ row.operator }} 阈值</template>
            <template v-else-if="row.ruleType === 'run_hours'">累计运行时长 {{ row.operator }} 阈值</template>
            <template v-else-if="row.ruleType === 'fault_freq'">近30天故障次数 {{ row.operator }} 阈值</template>
            <template v-else><span class="mono">{{ row.metricKey }}</span></template>
          </template>
        </el-table-column>
        <el-table-column label="警告阈值" width="92">
          <template #default="{ row }">{{ row.warnValue ?? '-' }}</template>
        </el-table-column>
        <el-table-column label="严重阈值" width="92">
          <template #default="{ row }">{{ row.critValue ?? '-' }}</template>
        </el-table-column>
        <el-table-column prop="unit" label="单位" width="70" />
        <el-table-column label="启用" width="80">
          <template #default="{ row }">
            <el-switch v-model="row.enabled" :active-value="1" :inactive-value="0" :disabled="!isAdmin" @change="toggleRule(row)" />
          </template>
        </el-table-column>
        <el-table-column prop="description" label="说明" min-width="260" show-overflow-tooltip />
        <el-table-column v-if="isAdmin" label="操作" width="90" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="openRule(row)">编辑阈值</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <div class="panel risk-panel">
      <div class="panel-head risk-head">
        <div>
          <h3 class="panel-title">设备风险预测与主动提醒
            <span class="muted" style="font-weight: 400">（每 60 秒自动扫描 · 多因子可解释评分）</span>
          </h3>
          <div class="panel-sub">{{ riskOverview.model.description || '基于设备指标、维保、故障与运行状态预测潜在风险并主动提醒' }}</div>
        </div>
        <div class="risk-actions">
          <el-switch v-model="onlyMajorRisk" active-text="仅看中风险及以上" />
          <el-button v-if="canEvaluate" type="primary" :loading="riskEvaluating" @click="doEvaluateRisk">立即扫描风险</el-button>
        </div>
      </div>

      <div class="risk-kpis">
        <div class="risk-kpi">
          <span>监控设备</span>
          <b>{{ riskOverview.summary.monitored ?? 0 }}<small>台</small></b>
        </div>
        <div class="risk-kpi danger">
          <span>高风险 / 紧急</span>
          <b>{{ riskOverview.summary.highOrCritical ?? 0 }}<small>台</small></b>
        </div>
        <div class="risk-kpi warning">
          <span>中风险</span>
          <b>{{ riskOverview.summary.medium ?? 0 }}<small>台</small></b>
        </div>
        <div class="risk-kpi">
          <span>待处理风险提醒</span>
          <b>{{ riskOverview.summary.openAlerts ?? 0 }}<small>条</small></b>
        </div>
        <div class="risk-kpi muted">
          <span>最近评估</span>
          <b class="small">{{ riskOverview.generatedAt || '—' }}</b>
        </div>
      </div>

      <el-table :data="riskRows" v-loading="riskLoading" stripe max-height="360" empty-text="暂无风险评估结果">
        <el-table-column label="设备" min-width="150">
          <template #default="{ row }">
            <b>{{ row.name }}</b>
            <div class="muted risk-sub">{{ row.deviceNo }} · {{ row.location || '未设置位置' }}</div>
          </template>
        </el-table-column>
        <el-table-column prop="status" label="状态" width="82" />
        <el-table-column label="风险分" width="120">
          <template #default="{ row }">
            <div class="risk-score-cell">
              <b :style="{ color: riskColor(row.riskLevel) }">{{ row.riskScore }}</b>
              <div class="risk-bar">
                <i :style="{ width: Math.min(100, Number(row.riskScore)) + '%', background: riskColor(row.riskLevel) }"></i>
              </div>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="等级" width="86">
          <template #default="{ row }">
            <el-tag size="small" :type="riskTagType(row.riskLevel)" :effect="row.riskLevel === '紧急' ? 'dark' : 'light'">{{ row.riskLevel }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="riskWindow" label="预测窗口" width="126" />
        <el-table-column prop="summary" label="主要依据" min-width="230" show-overflow-tooltip />
        <el-table-column prop="suggestion" label="处置建议" min-width="190" show-overflow-tooltip />
        <el-table-column label="操作" width="92" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="openRiskDetail(row)">因子明细</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div class="risk-note">
        评分构成：指标逼近阈值 35 + 劣化趋势 10 + 维保倒计时 15 + 近30天故障频次 20 + 累计运行时长 10 + 当前异常状态 10。
        风险分 ≥55 判定为高风险及以上并生成提醒；预测窗口：高风险「未来 24-72 小时」、中风险「未来 3-7 天」、低风险「未来 7 天内低概率」。
      </div>

      <div class="risk-alerts-head">
        <h4>风险提醒记录 <span class="muted" style="font-weight: 400">（高风险及以上自动生成；已处理/已忽略后，仅当风险等级升级或分数再上升 5 分才重新提醒）</span></h4>
      </div>
      <el-table :data="riskAlerts" v-loading="riskLoading" stripe :empty-text="'暂无风险提醒，点击「立即扫描风险」生成'">
        <el-table-column prop="riskNo" label="提醒编号" width="146" />
        <el-table-column prop="deviceName" label="设备" width="120" show-overflow-tooltip />
        <el-table-column label="等级" width="80">
          <template #default="{ row }">
            <el-tag size="small" :type="riskTagType(row.riskLevel)" :effect="row.riskLevel === '紧急' ? 'dark' : 'light'">{{ row.riskLevel }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="风险分" width="76">
          <template #default="{ row }"><b :style="{ color: riskColor(row.riskLevel) }">{{ row.riskScore }}</b></template>
        </el-table-column>
        <el-table-column label="状态" width="82">
          <template #default="{ row }">
            <el-tag size="small" :type="row.status === '未处理' ? 'danger' : row.status === '已处理' ? 'success' : 'info'" effect="plain">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="summary" label="风险摘要" min-width="230" show-overflow-tooltip />
        <el-table-column prop="triggeredAt" label="触发时间" width="150" />
        <el-table-column label="操作" width="186" fixed="right">
          <template #default="{ row }">
            <template v-if="row.status === '未处理'">
              <el-button v-if="canIgnore" link type="danger" @click="doConvertRisk(row)">转工单</el-button>
              <el-button v-if="canHandle" link type="primary" @click="doHandleRisk(row, false)">处理</el-button>
              <el-button v-if="canIgnore" link type="warning" @click="doHandleRisk(row, true)">忽略</el-button>
            </template>
            <template v-else>
              <el-button v-if="row.workOrderNo" link type="success" @click="goOrder(row.workOrderId)">{{ row.workOrderNo }}</el-button>
              <span v-else class="muted">{{ row.handlerName || '—' }}<template v-if="row.handledAt"> · {{ (row.handledAt || '').slice(5, 16) }}</template></span>
            </template>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <el-dialog v-model="riskDialogVisible" :title="`设备风险因子明细 · ${riskDetail.name || ''}`" width="680px">
      <template v-if="riskDetail">
        <div class="risk-detail-head">
          <div>
            <div class="muted">{{ riskDetail.deviceNo }} · {{ riskDetail.location || '未设置位置' }} · 状态 {{ riskDetail.status }}</div>
            <div class="risk-detail-score" :style="{ color: riskColor(riskDetail.riskLevel) }">{{ riskDetail.riskScore }} 分
              <el-tag size="small" :type="riskTagType(riskDetail.riskLevel)">{{ riskDetail.riskLevel }}</el-tag>
            </div>
          </div>
          <div class="risk-detail-window">预测窗口：{{ riskDetail.riskWindow }}</div>
        </div>
        <p class="risk-detail-line"><b>主要依据：</b>{{ riskDetail.summary }}</p>
        <p class="risk-detail-line"><b>处置建议：</b>{{ riskDetail.suggestion }}</p>
        <el-table :data="riskDetail.factors || []" size="small" border>
          <el-table-column prop="label" label="评分因子" width="130" />
          <el-table-column label="得分 / 满分" width="104">
            <template #default="{ row }"><b>{{ row.score }}</b> / {{ row.max }}</template>
          </el-table-column>
          <el-table-column label="权重占比" width="140">
            <template #default="{ row }">
              <div class="risk-bar wide"><i :style="{ width: Math.round(row.score / row.max * 100) + '%', background: riskColor(riskDetail.riskLevel) }"></i></div>
            </template>
          </el-table-column>
          <el-table-column prop="detail" label="判断依据" min-width="220" />
        </el-table>
      </template>
      <template #footer>
        <el-button @click="riskDialogVisible = false">关闭</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="ruleVisible" :title="`编辑规则 · ${ruleForm.ruleName || ''}`" width="520px">
      <el-form label-width="96px">
        <el-form-item label="规则编码"><el-input :model-value="ruleForm.ruleCode" disabled /></el-form-item>
        <el-form-item label="比较符">
          <el-select v-model="ruleForm.operator" style="width: 120px">
            <el-option v-for="op in ['>', '>=', '<', '<=']" :key="op" :label="op" :value="op" />
          </el-select>
        </el-form-item>
        <el-form-item label="警告阈值">
          <el-input-number v-model="ruleForm.warnValue" :precision="2" :step="1" />
        </el-form-item>
        <el-form-item label="严重阈值">
          <el-input-number v-model="ruleForm.critValue" :precision="2" :step="1" />
        </el-form-item>
        <el-form-item label="启用"><el-switch v-model="ruleForm.enabledBool" /></el-form-item>
        <el-form-item label="说明"><el-input v-model="ruleForm.description" type="textarea" :rows="2" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="ruleVisible = false">取消</el-button>
        <el-button type="primary" :loading="savingRule" @click="saveRule">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useUserStore } from '../stores/user'
import { getAlerts, getAlertSummary, evaluateAlerts, handleAlert, ignoreAlert, getAlertRules, updateAlertRule,
  getRiskOverview, getRiskAlerts, evaluateRisk, handleRiskAlert, ignoreRiskAlert, convertRiskAlertToWorkOrder } from '../api'

const router = useRouter()
const store = useUserStore()
const isAdmin = computed(() => store.isAdmin)
const canEvaluate = computed(() => store.hasRole('ADMIN', 'DISPATCHER'))
const canHandle = computed(() => store.hasRole('ADMIN', 'DISPATCHER', 'ENGINEER'))
const canIgnore = computed(() => store.hasRole('ADMIN', 'DISPATCHER'))

const loading = ref(false)
const evaluating = ref(false)
const rows = ref([])
const total = ref(0)
const summary = reactive({ open: 0, severe: 0, warning: 0, handled: 0, ignored: 0, total: 0, rulesTotal: 0, rulesEnabled: 0 })
const rules = ref([])
const query = reactive({ status: '', level: '', keyword: '', page: 1, size: 10 })
const filtered = ref(false)

const statCards = computed(() => [
  { label: '未处理预警', value: summary.open, unit: '条', desc: `累计触发 ${summary.total} 条`, color: '#c0392b' },
  { label: '严重预警', value: summary.severe, unit: '条', desc: '超过严重阈值，建议立即处置', color: '#8c1d25' },
  { label: '警告预警', value: summary.warning, unit: '条', desc: '超过警告阈值，关注趋势变化', color: '#b0741f' },
  { label: '已处理', value: summary.handled, unit: '条', desc: '现场已核查并关闭', color: '#2f6b46' },
  { label: '已忽略', value: summary.ignored, unit: '条', desc: '误报或无需处置', color: '#7a7a7a' }
])
const enabledCount = computed(() => rules.value.filter((r) => r.enabled === 1).length)
const emptyText = computed(() => (filtered.value ? '当前筛选条件下暂无预警记录' : '暂无预警记录，点击右上角「立即评估」运行规则引擎'))

// ---- 设备风险预测与主动提醒 ----
const riskLoading = ref(false)
const riskEvaluating = ref(false)
const onlyMajorRisk = ref(true)
const riskOverview = reactive({ generatedAt: '', model: {}, summary: {}, devices: [] })
const riskAlerts = ref([])
const riskRows = computed(() => {
  const list = riskOverview.devices || []
  return onlyMajorRisk.value ? list.filter((d) => Number(d.riskScore) >= 35) : list
})
const riskDialogVisible = ref(false)
const riskDetail = ref({})

function riskColor(level) {
  if (level === '紧急') return '#8c1d25'
  if (level === '高风险') return '#c0392b'
  if (level === '中风险') return '#b0741f'
  return '#2f6b46'
}
function riskTagType(level) {
  if (level === '紧急' || level === '高风险') return 'danger'
  if (level === '中风险') return 'warning'
  return 'success'
}
function openRiskDetail(row) {
  riskDetail.value = row
  riskDialogVisible.value = true
}

async function loadRisk() {
  riskLoading.value = true
  try {
    const [ov, al] = await Promise.all([getRiskOverview(), getRiskAlerts({ limit: 20 })])
    Object.keys(riskOverview).forEach((k) => delete riskOverview[k])
    Object.assign(riskOverview, ov || {})
    riskAlerts.value = al || []
  } catch (e) { /* 风险预测失败不影响规则预警展示 */ } finally {
    riskLoading.value = false
  }
}

async function doEvaluateRisk() {
  riskEvaluating.value = true
  try {
    const r = await evaluateRisk()
    ElMessage.success(`风险扫描完成：监控 ${r.monitored} 台，高风险 ${r.highRisk} 台、紧急 ${r.critical} 台，新建提醒 ${r.created} 条、升级 ${r.escalated} 条、更新 ${r.updated} 条，未处理共 ${r.open} 条（${r.durationMs} ms）`)
    await loadRisk()
  } finally {
    riskEvaluating.value = false
  }
}

async function doHandleRisk(row, ignore) {
  let note = ''
  try {
    const res = await ElMessageBox.prompt(
      ignore ? '请填写忽略原因（可选）：' : '请填写处置说明（可选）：',
      `${ignore ? '忽略风险提醒' : '处理风险提醒'} · ${row.riskNo}`,
      { confirmButtonText: ignore ? '确认忽略' : '确认处理', cancelButtonText: '取消', inputValue: '' }
    )
    note = res.value || ''
  } catch (e) {
    return
  }
  if (ignore) await ignoreRiskAlert(row.id, note)
  else await handleRiskAlert(row.id, note)
  ElMessage.success(ignore ? '已忽略该风险提醒' : '已处理该风险提醒')
  await loadRisk()
}

function goOrder(id) {
  if (id) router.push(`/work-orders/${id}`)
}

async function doConvertRisk(row) {
  try {
    await ElMessageBox.confirm(
      `将设备「${row.deviceName}」的${row.riskLevel}风险提醒转为预防性检修工单（紧急度：高）？生成后提醒自动置为已处理。`,
      `转预防性工单 · ${row.riskNo}`,
      { confirmButtonText: '确认转工单', cancelButtonText: '取消', type: 'warning' }
    )
  } catch (e) {
    return
  }
  const res = await convertRiskAlertToWorkOrder(row.id)
  ElMessage.success(res.created ? `已生成预防性检修工单 ${res.workOrderNo}` : `该提醒已关联工单 ${res.workOrderNo}`)
  await loadRisk()
}

async function load(p) {
  if (p) query.page = p
  loading.value = true
  try {
    const params = { page: query.page, size: query.size }
    if (query.status) params.status = query.status
    if (query.level) params.level = query.level
    if (query.keyword.trim()) params.keyword = query.keyword.trim()
    filtered.value = !!(query.status || query.level || query.keyword.trim())
    const data = await getAlerts(params)
    rows.value = data.records || []
    total.value = data.total || 0
  } finally {
    loading.value = false
  }
}

async function loadSummary() {
  try {
    const s = await getAlertSummary()
    Object.assign(summary, s)
  } catch (e) { /* ignore */ }
}

async function loadRules() {
  try {
    rules.value = await getAlertRules()
  } catch (e) { /* ignore */ }
}

async function reloadAll() {
  await Promise.all([load(query.page), loadSummary(), loadRules(), loadRisk()])
}

async function doEvaluate() {
  evaluating.value = true
  try {
    const r = await evaluateAlerts()
    ElMessage.success(`评估完成：检查 ${r.checked} 项，新建 ${r.created} 条，升级 ${r.escalated} 条，未处理共 ${r.open} 条（${r.durationMs} ms）`)
    await reloadAll()
  } finally {
    evaluating.value = false
  }
}

async function doHandle(row, ignore) {
  const title = ignore ? '忽略预警' : '处理预警'
  let note = ''
  try {
    const res = await ElMessageBox.prompt(
      ignore ? '请填写忽略原因（可选）：' : '请填写处理说明（可选）：',
      `${title} · ${row.alertNo}`,
      { confirmButtonText: ignore ? '确认忽略' : '确认处理', cancelButtonText: '取消', inputValue: '' }
    )
    note = res.value || ''
  } catch (e) {
    return
  }
  if (ignore) await ignoreAlert(row.id, note)
  else await handleAlert(row.id, note)
  ElMessage.success(ignore ? '已忽略该预警' : '已处理该预警')
  await reloadAll()
}

async function toggleRule(row) {
  try {
    await updateAlertRule(row.id, { operator: row.operator, warnValue: row.warnValue, critValue: row.critValue, enabled: row.enabled, description: row.description })
    ElMessage.success(`规则「${row.ruleName}」已${row.enabled ? '启用' : '停用'}`)
    await Promise.all([loadSummary(), load(query.page)])
  } catch (e) {
    row.enabled = row.enabled ? 0 : 1
  }
}

const ruleVisible = ref(false)
const savingRule = ref(false)
const ruleForm = reactive({ id: null, ruleName: '', ruleCode: '', operator: '>', warnValue: 0, critValue: 0, enabledBool: true, description: '' })

function openRule(row) {
  Object.assign(ruleForm, {
    id: row.id,
    ruleName: row.ruleName,
    ruleCode: row.ruleCode,
    operator: row.operator,
    warnValue: Number(row.warnValue),
    critValue: row.critValue == null ? 0 : Number(row.critValue),
    enabledBool: row.enabled === 1,
    description: row.description || ''
  })
  ruleVisible.value = true
}

async function saveRule() {
  savingRule.value = true
  try {
    await updateAlertRule(ruleForm.id, {
      operator: ruleForm.operator,
      warnValue: ruleForm.warnValue,
      critValue: ruleForm.critValue,
      enabled: ruleForm.enabledBool ? 1 : 0,
      description: ruleForm.description
    })
    ElMessage.success('规则已保存，下一次评估生效')
    ruleVisible.value = false
    await reloadAll()
  } finally {
    savingRule.value = false
  }
}

onMounted(reloadAll)
</script>

<style scoped>
.hero {
  display: flex; justify-content: space-between; align-items: center; gap: 16px; flex-wrap: wrap;
  background: linear-gradient(110deg, #5b141b 0%, #8c1d25 55%, #a9792f 130%);
  color: #fff; border-radius: 14px; padding: 22px 26px;
  box-shadow: 0 8px 24px rgba(91, 20, 27, 0.25);
}
.hero-title { margin: 0; font-size: 21px; letter-spacing: 1px; }
.hero-sub { margin: 8px 0 0; font-size: 13px; color: #f1e0cf; }
.hero-actions { display: flex; gap: 10px; }
.hero-actions .el-button--primary { background: #fff; color: #8c1d25; border-color: #fff; }
.hero-actions .el-button--primary:hover { background: #f7ead9; border-color: #f7ead9; color: #8c1d25; }
.hero-actions .el-button:not(.el-button--primary) { background: rgba(255, 255, 255, 0.12); border-color: rgba(255, 255, 255, 0.4); color: #fff; }
.stat-grid { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 14px; }
.stat-card { background: #fff; border-radius: 12px; padding: 16px 18px; border: 1px solid rgba(218, 207, 195, 0.6); box-shadow: 0 2px 10px rgba(60, 40, 20, 0.05); }
.stat-label { font-size: 12.5px; color: var(--cup-muted); }
.stat-value { font-size: 28px; font-weight: 800; margin: 6px 0 4px; line-height: 1.1; }
.stat-unit { font-size: 13px; font-weight: 500; margin-left: 4px; color: var(--cup-muted); }
.stat-desc { font-size: 11.5px; color: #94887c; line-height: 1.5; }
@media (max-width: 1280px) { .stat-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); } }

.risk-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; flex-wrap: wrap; }
.risk-head .panel-sub { font-size: 12px; color: #94887c; margin-top: 6px; line-height: 1.6; max-width: 900px; }
.risk-actions { display: flex; align-items: center; gap: 14px; flex-wrap: wrap; }
.risk-kpis { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 12px; margin: 14px 0; }
.risk-kpi { border: 1px solid rgba(218, 207, 195, 0.7); border-radius: 10px; padding: 12px 14px; background: #fcfaf7; }
.risk-kpi span { display: block; font-size: 12px; color: var(--cup-muted); }
.risk-kpi b { display: block; font-size: 24px; line-height: 1.2; margin-top: 4px; color: #2f2a24; }
.risk-kpi b.small { font-size: 13px; font-weight: 600; margin-top: 8px; color: #6d6257; }
.risk-kpi small { font-size: 12px; font-weight: 400; color: var(--cup-muted); margin-left: 3px; }
.risk-kpi.danger { border-color: #ecc4bd; background: #fff7f5; }
.risk-kpi.danger b { color: #b32c22; }
.risk-kpi.warning { border-color: #eddbb8; background: #fffaf0; }
.risk-kpi.warning b { color: #a86a15; }
.risk-kpi.muted b { color: #6d6257; }
.risk-sub { font-size: 11.5px; margin-top: 2px; }
.risk-score-cell { display: flex; align-items: center; gap: 8px; }
.risk-score-cell b { width: 34px; font-size: 15px; }
.risk-bar { flex: 1; height: 6px; border-radius: 999px; background: #ece5dc; overflow: hidden; min-width: 44px; }
.risk-bar.wide { min-width: 100px; }
.risk-bar i { display: block; height: 100%; border-radius: 999px; }
.risk-note { font-size: 12px; color: #8a7d70; line-height: 1.7; margin-top: 10px; padding: 8px 12px; background: #faf6f0; border-radius: 8px; }
.risk-alerts-head { margin: 18px 0 8px; }
.risk-alerts-head h4 { margin: 0; font-size: 14px; color: #3d342c; }
.risk-detail-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 12px; }
.risk-detail-score { font-size: 26px; font-weight: 800; margin-top: 6px; display: flex; align-items: center; gap: 8px; }
.risk-detail-window { font-size: 13px; color: #6d6257; background: #faf6f0; padding: 6px 10px; border-radius: 8px; }
.risk-detail-line { font-size: 13px; line-height: 1.7; margin: 8px 0; color: #3d342c; }
@media (max-width: 1000px) { .risk-kpis { grid-template-columns: repeat(3, minmax(0, 1fr)); } }
</style>