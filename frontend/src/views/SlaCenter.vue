<template>
  <div class="page">
    <div class="panel">
      <div class="sla-head">
        <div>
          <h3 class="panel-title">SLA 与值班中心</h3>
          <p class="muted">按紧急程度对工单响应/解决时限进行监控，超时或即将超时自动升级并通知负责人、调度与当班值班人。</p>
        </div>
        <div class="sla-actions">
          <el-button size="small" @click="load">刷新</el-button>
          <el-button v-if="canManage" size="small" type="primary" :loading="scanning" @click="scan">立即扫描</el-button>
        </div>
      </div>
      <div class="sla-kpis">
        <div class="sla-kpi"><span>在办工单</span><b>{{ summary.active }}</b></div>
        <div class="sla-kpi danger"><span>响应超时</span><b>{{ summary.responseOverdue }}</b></div>
        <div class="sla-kpi danger"><span>解决超时</span><b>{{ summary.resolveOverdue }}</b></div>
        <div class="sla-kpi warn"><span>即将超时</span><b>{{ summary.warning }}</b></div>
        <div class="sla-kpi success"><span>按期完成率</span><b>{{ summary.onTimeRate }}%</b></div>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head-row">
        <h3 class="panel-title">工单 SLA 监控</h3>
        <span class="muted">共 {{ orders.length }} 条在办 / 近期超时工单</span>
      </div>
      <el-table :data="orders" size="small" stripe>
        <el-table-column label="工单号" width="142">
          <template #default="{ row }">
            <el-link type="primary" :underline="false" @click="goOrder(row.id)">{{ row.orderNo }}</el-link>
          </template>
        </el-table-column>
        <el-table-column prop="title" label="标题" min-width="170" show-overflow-tooltip />
        <el-table-column prop="deviceName" label="设备" width="120" show-overflow-tooltip />
        <el-table-column prop="urgency" label="紧急度" width="72" align="center" />
        <el-table-column prop="status" label="状态" width="88" align="center" />
        <el-table-column prop="assigneeName" label="负责人" width="84">
          <template #default="{ row }">{{ row.assigneeName || '未指派' }}</template>
        </el-table-column>
        <el-table-column prop="slaResponseDue" label="响应截止" width="146" show-overflow-tooltip />
        <el-table-column prop="slaResolveDue" label="解决截止" width="146" show-overflow-tooltip />
        <el-table-column label="SLA状态" width="112" align="center">
          <template #default="{ row }">
            <el-tag size="small" :type="slaTagType(row.slaStatus)">
              {{ row.slaStatus }}<template v-if="row.slaOverdueMinutes"> +{{ row.slaOverdueMinutes }}m</template>
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="70" align="center">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="goOrder(row.id)">详情</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <div class="sla-grid">
      <div class="panel">
        <div class="panel-head-row">
          <h3 class="panel-title">SLA 策略</h3>
          <span class="muted">按紧急度配置响应/解决时限（分钟）</span>
        </div>
        <el-table :data="policies" size="small" stripe>
          <el-table-column prop="urgency" label="紧急度" width="80" align="center" />
          <el-table-column prop="respondMinutes" label="响应时限(分)" width="110" align="center" />
          <el-table-column prop="resolveMinutes" label="解决时限(分)" width="110" align="center" />
          <el-table-column label="操作" min-width="80" align="center">
            <template #default="{ row }">
              <el-button v-if="isAdmin" link type="primary" size="small" @click="openPolicy(row)">编辑</el-button>
              <span v-else class="muted">仅管理员可改</span>
            </template>
          </el-table-column>
        </el-table>
      </div>

      <div class="panel">
        <div class="panel-head-row">
          <h3 class="panel-title">今日值班</h3>
          <span class="muted">白班 08:00-20:00 / 夜班 20:00-次日 08:00</span>
        </div>
        <div class="oncall-current">
          <div class="oncall-shift">
            <span class="muted">当前班次</span>
            <b>{{ current.shiftType || '-' }}</b>
            <span class="muted">{{ current.date || '' }}</span>
          </div>
          <div v-if="(current.onDuty || []).length" class="oncall-people">
            <div v-for="p in current.onDuty" :key="p.id || p.userId" class="oncall-person">
              <span class="dot"></span>{{ p.userName || p.name || p.userId }}
              <span class="muted">{{ p.phone || '' }}</span>
            </div>
          </div>
          <div v-else class="muted">当前班次暂无值班安排</div>
        </div>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head-row">
        <h3 class="panel-title">值班安排</h3>
        <div class="oncall-tools">
          <el-date-picker v-model="range" type="daterange" value-format="YYYY-MM-DD" size="small" style="width: 230px"
            start-placeholder="开始日期" end-placeholder="结束日期" @change="loadOnCall" />
          <el-button v-if="canManage" size="small" type="primary" @click="openOnCall()">新增值班</el-button>
        </div>
      </div>
      <el-table :data="onCalls" size="small" stripe>
        <el-table-column prop="shiftDate" label="值班日期" width="110" />
        <el-table-column prop="shiftType" label="班次" width="76" align="center" />
        <el-table-column prop="userName" label="值班人" width="100" />
        <el-table-column prop="phone" label="联系电话" width="120" />
        <el-table-column prop="remark" label="备注" min-width="140" show-overflow-tooltip />
        <el-table-column v-if="canManage" label="操作" width="120" align="center">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="openOnCall(row)">编辑</el-button>
            <el-button v-if="isAdmin" link type="danger" size="small" @click="removeOnCall(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <el-dialog v-model="policyVisible" title="编辑 SLA 策略" width="420px">
      <el-form :model="policyForm" label-width="110px" size="small">
        <el-form-item label="紧急度"><el-input v-model="policyForm.urgency" disabled /></el-form-item>
        <el-form-item label="响应时限(分钟)"><el-input-number v-model="policyForm.respondMinutes" :min="1" :step="5" style="width: 100%" /></el-form-item>
        <el-form-item label="解决时限(分钟)"><el-input-number v-model="policyForm.resolveMinutes" :min="1" :step="15" style="width: 100%" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="policyVisible = false">取消</el-button>
        <el-button type="primary" :loading="savingPolicy" @click="savePolicy">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="onCallVisible" :title="onCallForm.id ? '编辑值班安排' : '新增值班安排'" width="440px">
      <el-form :model="onCallForm" label-width="90px" size="small">
        <el-form-item label="值班日期"><el-date-picker v-model="onCallForm.shiftDate" type="date" value-format="YYYY-MM-DD" style="width: 100%" /></el-form-item>
        <el-form-item label="班次">
          <el-select v-model="onCallForm.shiftType" style="width: 100%">
            <el-option label="白班" value="白班" />
            <el-option label="夜班" value="夜班" />
          </el-select>
        </el-form-item>
        <el-form-item label="值班人">
          <el-select v-model="onCallForm.userId" filterable style="width: 100%">
            <el-option v-for="u in users" :key="u.id" :label="u.realName || u.name || u.username" :value="u.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="备注"><el-input v-model="onCallForm.remark" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="onCallVisible = false">取消</el-button>
        <el-button type="primary" :loading="savingOnCall" @click="saveOnCall">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useUserStore } from '../stores/user'
import {
  getSlaOverview, updateSlaPolicy, evaluateSla,
  getOnCallList, getOnCallCurrent, saveOnCall as createOnCall, updateOnCall, deleteOnCall, getUsers, getEngineers
} from '../api'

const router = useRouter()
const store = useUserStore()
const canManage = computed(() => store.hasRole('ADMIN', 'DISPATCHER'))
const isAdmin = computed(() => store.hasRole('ADMIN'))

const loading = ref(false)
const scanning = ref(false)
const orders = ref([])
const policies = ref([])
const summary = reactive({ active: 0, responseOverdue: 0, resolveOverdue: 0, warning: 0, onTimeRate: 0 })
const current = reactive({ date: '', shiftType: '', onDuty: [] })
const onCalls = ref([])
const users = ref([])
const range = ref([])

const policyVisible = ref(false)
const savingPolicy = ref(false)
const policyForm = reactive({ urgency: '', respondMinutes: 60, resolveMinutes: 240 })

const onCallVisible = ref(false)
const savingOnCall = ref(false)
const onCallForm = reactive({ id: null, shiftDate: '', shiftType: '白班', userId: null, remark: '' })

function fmt(d) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}
function initRange() {
  const today = new Date()
  const from = new Date(today); from.setDate(today.getDate() - 1)
  const to = new Date(today); to.setDate(today.getDate() + 6)
  range.value = [fmt(from), fmt(to)]
}
function slaTagType(s) {
  if ((s || '').includes('超时')) return 'danger'
  if (s === '即将超时') return 'warning'
  if (s === '已完成') return 'success'
  if (s === '已取消') return 'info'
  return 'primary'
}

async function load() {
  loading.value = true
  try {
    const res = await getSlaOverview()
    orders.value = res.orders || []
    policies.value = res.policies || []
    Object.assign(summary, { active: 0, responseOverdue: 0, resolveOverdue: 0, warning: 0, onTimeRate: 0 }, res.summary || {})
    const cur = res.oncall || (await getOnCallCurrent())
    Object.assign(current, { date: '', shiftType: '', onDuty: [] }, cur || {})
    await loadOnCall()
  } finally {
    loading.value = false
  }
}
async function loadOnCall() {
  if (!range.value || range.value.length !== 2) initRange()
  onCalls.value = await getOnCallList({ from: range.value[0], to: range.value[1] })
}
async function scan() {
  scanning.value = true
  try {
    const res = await evaluateSla()
    ElMessage.success(`扫描完成：响应超时 ${res.responseOverdue}，解决超时 ${res.resolveOverdue}，新通知 ${res.created} 条`)
    load()
  } finally {
    scanning.value = false
  }
}
function goOrder(id) { router.push(`/work-orders/${id}`) }

function openPolicy(row) {
  Object.assign(policyForm, row)
  policyVisible.value = true
}
async function savePolicy() {
  savingPolicy.value = true
  try {
    await updateSlaPolicy(policyForm.urgency, { respondMinutes: policyForm.respondMinutes, resolveMinutes: policyForm.resolveMinutes })
    ElMessage.success('SLA 策略已保存')
    policyVisible.value = false
    load()
  } finally {
    savingPolicy.value = false
  }
}

function openOnCall(row) {
  if (row) {
    Object.assign(onCallForm, { id: row.id, shiftDate: row.shiftDate, shiftType: row.shiftType, userId: row.userId, remark: row.remark || '' })
  } else {
    Object.assign(onCallForm, { id: null, shiftDate: fmt(new Date()), shiftType: '白班', userId: null, remark: '' })
  }
  onCallVisible.value = true
}
async function saveOnCall() {
  if (!onCallForm.shiftDate || !onCallForm.userId) { ElMessage.warning('请选择值班日期和值班人'); return }
  savingOnCall.value = true
  try {
    if (onCallForm.id) await updateOnCall(onCallForm.id, { ...onCallForm })
    else await createOnCall({ ...onCallForm })
    ElMessage.success('值班安排已保存')
    onCallVisible.value = false
    load()
  } finally {
    savingOnCall.value = false
  }
}
async function removeOnCall(row) {
  await ElMessageBox.confirm(`确认删除 ${row.shiftDate} ${row.shiftType} 的值班安排？`, '删除值班', { type: 'warning' })
  await deleteOnCall(row.id)
  ElMessage.success('已删除')
  load()
}

onMounted(async () => {
  initRange()
  if (canManage.value) {
    try {
      if (isAdmin.value) {
        const res = await getUsers({ page: 1, size: 100 })
        users.value = res.records || res || []
      } else {
        users.value = await getEngineers()
      }
    } catch (e) { users.value = [] }
  }
  load()
})
</script>

<style scoped>
.sla-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; flex-wrap: wrap; }
.sla-head .panel-title { margin: 0 0 4px; }
.sla-head p { margin: 0; font-size: 12.5px; }
.sla-actions { display: flex; gap: 8px; align-items: center; }
.sla-kpis { display: grid; grid-template-columns: repeat(5, minmax(120px, 1fr)); gap: 10px; margin-top: 12px; }
.sla-kpi { background: #fbf7ef; border: 1px solid #eadfd0; border-radius: 10px; padding: 10px 12px; }
.sla-kpi span { display: block; font-size: 12px; color: #8a7b6c; }
.sla-kpi b { font-size: 24px; color: #3b312a; }
.sla-kpi.danger b { color: #b03a2e; }
.sla-kpi.warn b { color: #b0741f; }
.sla-kpi.success b { color: #2f6b46; }
.panel-head-row { display: flex; justify-content: space-between; align-items: center; gap: 10px; margin-bottom: 10px; flex-wrap: wrap; }
.panel-head-row .panel-title { margin: 0; }
.sla-grid { display: grid; grid-template-columns: 1.25fr 1fr; gap: 14px; }
.oncall-current { display: flex; flex-direction: column; gap: 8px; }
.oncall-shift { display: flex; align-items: baseline; gap: 10px; }
.oncall-shift b { font-size: 20px; color: #8c1d25; }
.oncall-people { display: flex; flex-direction: column; gap: 4px; }
.oncall-person { display: flex; align-items: center; gap: 6px; font-size: 14px; }
.oncall-person .dot { width: 8px; height: 8px; border-radius: 50%; background: #2f6b46; }
.oncall-tools { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
@media (max-width: 1000px) {
  .sla-kpis { grid-template-columns: repeat(2, 1fr); }
  .sla-grid { grid-template-columns: 1fr; }
}
</style>
