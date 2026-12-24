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
import { ElMessage, ElMessageBox } from 'element-plus'
import { useUserStore } from '../stores/user'
import { getAlerts, getAlertSummary, evaluateAlerts, handleAlert, ignoreAlert, getAlertRules, updateAlertRule } from '../api'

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
  await Promise.all([load(query.page), loadSummary(), loadRules()])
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
</style>