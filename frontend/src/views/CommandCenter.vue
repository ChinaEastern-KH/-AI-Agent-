<template>
  <div class="cmd-screen">
    <header class="cmd-header">
      <div class="brand">
        <div class="logo">AI</div>
        <div>
          <div class="title">智能设备运维 · 应急指挥大屏</div>
          <div class="sub">可视化应急指挥 · 跨部门调度 · 实时预警联动　<span class="tenant">租户：{{ store.user?.tenantName || '默认租户' }}</span></div>
        </div>
      </div>
      <div class="header-right">
        <div class="clock">
          <div class="clock-time">{{ clock }}</div>
          <div class="clock-date">{{ today }}</div>
        </div>
        <div class="live"><i class="dot"></i>自动刷新 10s · 上次 {{ lastUpdated }}</div>
        <el-button size="small" @click="load(true)">立即刷新</el-button>
        <el-button size="small" type="primary" plain @click="$router.push('/dashboard')">返回后台</el-button>
      </div>
    </header>

    <section class="kpi-row">
      <div class="kpi kpi-alert" v-for="k in kpiCards" :key="k.label">
        <div class="kpi-label">{{ k.label }}</div>
        <div class="kpi-value" :style="{ color: k.color }">{{ k.value }}<span class="kpi-unit">{{ k.unit }}</span></div>
        <div class="kpi-desc">{{ k.desc }}</div>
      </div>
    </section>

    <section class="cmd-grid">
      <!-- 左列 -->
      <div class="col">
        <div class="panel alert-panel">
          <div class="panel-head">
            <span>实时严重预警</span>
            <span class="badge" :class="{ danger: kpi.alertSevere > 0 }">{{ kpi.alertOpen }} 条未处理 / {{ kpi.alertSevere }} 条严重</span>
          </div>
          <div class="alert-list" v-if="(overview.severeAlerts || []).length">
            <div class="alert-item" v-for="a in overview.severeAlerts.slice(0, 10)" :key="a.id" :class="{ severe: a.level === '严重' }">
              <div class="alert-top">
                <span class="level" :class="{ critical: a.level === '严重' }">{{ a.level }}</span>
                <span class="device">{{ a.deviceName }}</span>
                <span class="time">{{ (a.triggeredAt || '').slice(11, 16) }}</span>
              </div>
              <div class="alert-rule">{{ a.ruleName }}</div>
              <div class="alert-msg">{{ a.message }}</div>
            </div>
          </div>
          <div v-else class="empty">当前没有未处理预警</div>
        </div>

        <div class="panel chart-panel">
          <div class="panel-head"><span>近 24 小时预警趋势</span><span class="muted">严重 / 警告</span></div>
          <div ref="trendChart" class="chart" style="height: 210px"></div>
        </div>
      </div>

      <!-- 中列 -->
      <div class="col">
        <div class="panel">
          <div class="panel-head">
            <span>在办工单 · 应急调度（{{ (overview.activeOrders || []).length }}）</span>
            <span class="muted">按紧急度与上报时间排序 · 待派单可一键智能派单</span>
          </div>
          <div class="order-table">
            <el-table :data="(overview.activeOrders || []).slice(0, 8)" size="small" :row-class-name="orderRowClass" @row-click="(row) => $router.push(`/work-orders/${row.id}`)">
              <el-table-column prop="orderNo" label="工单号" width="118" />
              <el-table-column label="故障 / 设备" min-width="170">
                <template #default="{ row }">
                  <div class="o-title">{{ row.title }}</div>
                  <div class="o-sub">{{ row.deviceName }} · {{ row.deviceLocation }}</div>
                </template>
              </el-table-column>
              <el-table-column label="紧急" width="56">
                <template #default="{ row }"><span class="tag" :class="'u-' + row.urgency">{{ row.urgency }}</span></template>
              </el-table-column>
              <el-table-column label="状态" width="78">
                <template #default="{ row }"><span class="tag status">{{ row.status }}</span></template>
              </el-table-column>
              <el-table-column label="负责人" width="74">
                <template #default="{ row }">{{ row.assigneeName || '未指派' }}</template>
              </el-table-column>
              <el-table-column label="时长" width="74">
                <template #default="{ row }">{{ row.elapsedMinutes }} 分</template>
              </el-table-column>
              <el-table-column label="协作" width="60">
                <template #default="{ row }">
                  <span v-if="row.collabPending" class="tag collab">{{ row.collabPending }} 待办</span>
                  <span v-else class="muted">—</span>
                </template>
              </el-table-column>
              <el-table-column label="操作" width="88" fixed="right">
                <template #default="{ row }">
                  <el-button v-if="row.status === '待派单'" link type="danger" size="small" :loading="dispatchingId === row.id" @click.stop="autoDispatch(row)">一键派单</el-button>
                  <el-button v-if="row.status !== '待派单'" link type="primary" size="small" @click.stop="openCollab(row)">跨部门</el-button>
                </template>
              </el-table-column>
            </el-table>
          </div>
        </div>

        <div class="panel-row">
          <div class="panel chart-panel">
            <div class="panel-head"><span>设备状态</span><span class="muted">共 {{ (overview.deviceStatus || {}).total || 0 }} 台</span></div>
            <div ref="deviceChart" class="chart" style="height: 210px"></div>
          </div>
          <div class="panel chart-panel">
            <div class="panel-head"><span>设备类别 × 月份 故障热力图</span><span class="muted">近 6 个月上报工单</span></div>
            <div ref="heatmapChart" class="chart" style="height: 210px"></div>
          </div>
        </div>
      </div>

      <!-- 右列 -->
      <div class="col">
        <div class="panel chart-panel">
          <div class="panel-head"><span>工程师负载</span><span class="muted">{{ kpi.engineerBusy }} 在办 / {{ kpi.engineerIdle }} 空闲</span></div>
          <div ref="engineerChart" class="chart" style="height: 180px"></div>
        </div>

        <div class="panel collab-panel">
          <div class="panel-head">
            <span>跨部门协作任务（{{ kpi.collabPending }} 待办）</span>
            <el-button size="small" type="warning" plain @click="openCollab()">＋ 新建协作</el-button>
          </div>
          <div class="collab-list" v-if="(overview.collabs || []).length">
            <div class="collab-item" v-for="c in overview.collabs.slice(0, 8)" :key="c.id">
              <div class="collab-top">
                <span class="dept">{{ c.deptName }}</span>
                <span class="tag" :class="'c-' + c.status">{{ c.status }}</span>
                <span class="time">{{ (c.createdAt || '').slice(5, 16) }}</span>
              </div>
              <div class="collab-task">{{ c.task }}</div>
              <div class="collab-meta">
                <span>{{ c.orderNo }} · {{ c.orderTitle }}</span>
                <span v-if="c.contact"> · 联系人 {{ c.contact }}</span>
              </div>
              <div class="collab-actions" v-if="c.status !== '已完成'">
                <el-button v-if="c.status === '待响应'" link type="primary" size="small" @click="setCollabStatus(c, '处理中')">开始处理</el-button>
                <el-button link type="success" size="small" @click="setCollabStatus(c, '已完成')">标记完成</el-button>
              </div>
            </div>
          </div>
          <div v-else class="empty">暂无跨部门协作任务，点击右上角「新建协作」发起调度</div>
        </div>
      </div>
    </section>

    <el-dialog v-model="collabVisible" title="新建跨部门协作调度" width="520px">
      <el-form label-width="92px">
        <el-form-item label="关联工单" required>
          <el-select v-model="collabForm.orderId" filterable placeholder="选择在办工单" style="width: 100%">
            <el-option v-for="o in overview.activeOrders || []" :key="o.id" :label="`${o.orderNo} ${o.title}（${o.deviceName}）`" :value="o.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="协作部门" required>
          <el-select v-model="collabForm.deptCode" placeholder="选择部门" style="width: 100%">
            <el-option v-for="d in overview.depts || []" :key="d.code" :label="d.name" :value="d.code" />
          </el-select>
        </el-form-item>
        <el-form-item label="协作任务" required>
          <el-input v-model="collabForm.task" type="textarea" :rows="2" maxlength="200" show-word-limit placeholder="如：立即断电并检查 3 号空压机主回路，配合设备部隔离故障点" />
        </el-form-item>
        <el-form-item label="对接人">
          <el-input v-model="collabForm.contact" placeholder="可选，如：电气值班 张工" maxlength="40" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="collabVisible = false">取消</el-button>
        <el-button type="warning" :loading="collabSaving" @click="submitCollab">发起协作调度</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, nextTick } from 'vue'
import { useRouter } from 'vue-router'
import * as echarts from 'echarts'
import { ElMessage } from 'element-plus'
import { useUserStore } from '../stores/user'
import { getCommandOverview, createCollab, updateCollabStatus, autoAssignWorkOrder } from '../api'

const router = useRouter()
const store = useUserStore()
const overview = reactive({})
const kpi = reactive({})
const clock = ref('')
const today = ref('')
const lastUpdated = ref('--:--:--')
const trendChart = ref()
const deviceChart = ref()
const heatmapChart = ref()
const engineerChart = ref()
let charts = []
let timer = null
let clockTimer = null
let resizeHandler = null
const dispatchingId = ref(null)

const collabVisible = ref(false)
const collabSaving = ref(false)
const collabForm = reactive({ orderId: null, deptCode: '', task: '', contact: '' })

const kpiCards = computed(() => [
  { label: '未处理预警', value: kpi.alertOpen ?? '-', unit: '条', desc: `严重 ${kpi.alertSevere ?? '-'} · 警告 ${kpi.alertWarning ?? '-'}`, color: '#ff6b6b' },
  { label: '严重预警', value: kpi.alertSevere ?? '-', unit: '条', desc: '需立即响应处置', color: '#ff9f43' },
  { label: '在办工单', value: kpi.orderActive ?? '-', unit: '张', desc: `待派单 ${kpi.orderPending ?? '-'} · 紧急 ${kpi.orderUrgentActive ?? '-'}`, color: '#4ea8ff' },
  { label: '在办工程师', value: `${kpi.engineerBusy ?? '-'}/${kpi.engineerCount ?? '-'}`, unit: '人', desc: `空闲 ${kpi.engineerIdle ?? '-'} 人可调度`, color: '#2ed573' },
  { label: '跨部门协作待办', value: kpi.collabPending ?? '-', unit: '项', desc: '设备/电气/安全/生产/IT 协同', color: '#f7b731' },
  { label: '维修中设备', value: kpi.deviceRepairing ?? '-', unit: '台', desc: `设备总数 ${kpi.deviceTotal ?? '-'} 台`, color: '#a29bfe' }
])

function orderRowClass({ row }) {
  return row.urgency === '高' ? 'urgent-row' : ''
}

function tickClock() {
  const d = new Date()
  const pad = (n) => String(n).padStart(2, '0')
  clock.value = `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
  today.value = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} 星期${'日一二三四五六'[d.getDay()]}`
}

async function load(manual = false) {
  try {
    const data = await getCommandOverview()
    Object.assign(overview, data)
    Object.keys(kpi).forEach((k) => delete kpi[k])
    Object.assign(kpi, data.kpi || {})
    const d = new Date(data.generatedAt || Date.now())
    const pad = (n) => String(n).padStart(2, '0')
    lastUpdated.value = `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
    if (manual) ElMessage.success('大屏数据已刷新')
    await nextTick()
    renderCharts()
  } catch (e) {
    if (manual) ElMessage.error('刷新失败：' + (e?.message || '未知错误'))
  }
}

function renderCharts() {
  const axisColor = '#7d8aa5'
  const splitColor = 'rgba(125,138,165,0.15)'
  charts.forEach((c) => c.dispose())
  charts = []

  // 1) 24h 预警趋势
  if (trendChart.value) {
    const t = overview.alertTrend || { hours: [], severe: [], warning: [] }
    const c = echarts.init(trendChart.value)
    c.setOption({
      backgroundColor: 'transparent',
      grid: { left: 34, right: 14, top: 30, bottom: 24 },
      tooltip: { trigger: 'axis' },
      legend: { right: 4, top: 0, textStyle: { color: axisColor, fontSize: 11 }, data: ['严重', '警告'] },
      xAxis: { type: 'category', data: t.hours || [], axisLabel: { color: axisColor, fontSize: 10, interval: 3 }, axisLine: { lineStyle: { color: splitColor } } },
      yAxis: { type: 'value', minInterval: 1, axisLabel: { color: axisColor, fontSize: 10 }, splitLine: { lineStyle: { color: splitColor } } },
      series: [
        { name: '严重', type: 'line', smooth: true, symbol: 'none', data: t.severe || [], lineStyle: { color: '#ff6b6b', width: 2 }, areaStyle: { color: 'rgba(255,107,107,0.18)' } },
        { name: '警告', type: 'line', smooth: true, symbol: 'none', data: t.warning || [], lineStyle: { color: '#f7b731', width: 2 }, areaStyle: { color: 'rgba(247,183,49,0.14)' } }
      ]
    })
    charts.push(c)
  }

  // 2) 设备状态
  if (deviceChart.value) {
    const s = overview.deviceStatus || {}
    const c = echarts.init(deviceChart.value)
    c.setOption({
      backgroundColor: 'transparent',
      tooltip: { trigger: 'item' },
      legend: { bottom: 0, textStyle: { color: axisColor, fontSize: 11 } },
      series: [{
        type: 'pie', radius: ['46%', '72%'], center: ['50%', '44%'], label: { color: '#cbd5e1', fontSize: 11, formatter: '{b}\n{c}' },
        data: [
          { name: '正常', value: s.normal || 0, itemStyle: { color: '#2ed573' } },
          { name: '维修中', value: s.repairing || 0, itemStyle: { color: '#4ea8ff' } },
          { name: '停用', value: s.stopped || 0, itemStyle: { color: '#7d8aa5' } }
        ]
      }]
    })
    charts.push(c)
  }

  // 3) 故障热力图
  if (heatmapChart.value) {
    const h = overview.faultHeatmap || { categories: [], months: [], data: [] }
    const c = echarts.init(heatmapChart.value)
    c.setOption({
      backgroundColor: 'transparent',
      tooltip: { position: 'top' },
      grid: { left: 8, right: 12, top: 8, bottom: 42, containLabel: true },
      xAxis: { type: 'category', data: h.months || [], axisLabel: { color: axisColor, fontSize: 10 }, splitArea: { show: true } },
      yAxis: { type: 'category', data: h.categories || [], axisLabel: { color: axisColor, fontSize: 10 } },
      visualMap: { min: 0, max: Math.max(3, ...(h.data || []).map((x) => x[2])), calculable: false, orient: 'horizontal', left: 'center', bottom: 0, textStyle: { color: axisColor, fontSize: 10 }, inRange: { color: ['#1b2740', '#3b5b92', '#e6a23c', '#ff5252'] } },
      series: [{ type: 'heatmap', data: h.data || [], label: { show: false } }]
    })
    charts.push(c)
  }

  // 4) 工程师负载
  if (engineerChart.value) {
    const list = overview.engineerLoads || []
    const c = echarts.init(engineerChart.value)
    c.setOption({
      backgroundColor: 'transparent',
      grid: { left: 8, right: 26, top: 10, bottom: 10, containLabel: true },
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      xAxis: { type: 'value', minInterval: 1, axisLabel: { color: axisColor, fontSize: 10 }, splitLine: { lineStyle: { color: splitColor } } },
      yAxis: { type: 'category', data: list.map((e) => e.realName), axisLabel: { color: '#cbd5e1', fontSize: 11 } },
      series: [{
        type: 'bar', barWidth: 14,
        data: list.map((e) => ({ value: e.active, itemStyle: { color: e.active >= 3 ? '#ff6b6b' : (e.active > 0 ? '#f7b731' : '#2ed573'), borderRadius: [0, 4, 4, 0] } })),
        label: { show: true, position: 'right', color: '#cbd5e1', fontSize: 11, formatter: '{c} 单' }
      }]
    })
    charts.push(c)
  }
}

async function autoDispatch(row) {
  dispatchingId.value = row.id
  try {
    await autoAssignWorkOrder(row.id)
    ElMessage.success(`工单 ${row.orderNo} 已按智能推荐完成派单`)
    await load()
  } catch (e) { /* 拦截器已提示 */ } finally {
    dispatchingId.value = null
  }
}

function openCollab(row) {
  collabForm.orderId = row ? row.id : null
  collabForm.deptCode = ''
  collabForm.task = ''
  collabForm.contact = ''
  collabVisible.value = true
}

async function submitCollab() {
  if (!collabForm.orderId) return ElMessage.warning('请选择关联工单')
  if (!collabForm.deptCode) return ElMessage.warning('请选择协作部门')
  if (!collabForm.task.trim()) return ElMessage.warning('请填写协作任务')
  collabSaving.value = true
  try {
    await createCollab(collabForm.orderId, { ...collabForm })
    ElMessage.success('已发起跨部门协作调度')
    collabVisible.value = false
    await load()
  } finally {
    collabSaving.value = false
  }
}

async function setCollabStatus(c, status) {
  await updateCollabStatus(c.id, { status })
  ElMessage.success(`协作任务已${status === '已完成' ? '完成' : '开始处理'}`)
  await load()
}

onMounted(() => {
  tickClock()
  clockTimer = setInterval(tickClock, 1000)
  load()
  timer = setInterval(() => load(), 10000)
  resizeHandler = () => charts.forEach((c) => c.resize())
  window.addEventListener('resize', resizeHandler)
})

onBeforeUnmount(() => {
  if (timer) clearInterval(timer)
  if (clockTimer) clearInterval(clockTimer)
  if (resizeHandler) window.removeEventListener('resize', resizeHandler)
  charts.forEach((c) => c.dispose())
})
</script>

<style scoped>
.cmd-screen {
  min-height: 100vh;
  background:
    radial-gradient(circle at 12% 0%, rgba(78, 168, 255, 0.16), transparent 34%),
    radial-gradient(circle at 88% 10%, rgba(255, 107, 107, 0.12), transparent 32%),
    linear-gradient(160deg, #0a1220 0%, #0d1729 55%, #08101c 100%);
  color: #dbe4f3;
  padding: 14px 20px 20px;
  box-sizing: border-box;
  font-family: 'Microsoft YaHei', 'PingFang SC', sans-serif;
}
.cmd-header { display: flex; align-items: center; justify-content: space-between; padding-bottom: 12px; border-bottom: 1px solid rgba(78, 168, 255, 0.22); }
.brand { display: flex; align-items: center; gap: 12px; }
.logo { width: 44px; height: 44px; border-radius: 10px; background: linear-gradient(135deg, #4ea8ff, #1e5fa8); color: #fff; font-weight: 800; display: flex; align-items: center; justify-content: center; font-size: 18px; box-shadow: 0 0 18px rgba(78, 168, 255, 0.45); }
.title { font-size: 22px; font-weight: 700; letter-spacing: 3px; color: #eaf3ff; text-shadow: 0 0 16px rgba(78, 168, 255, 0.45); }
.sub { font-size: 12px; color: #8ea2c0; margin-top: 4px; }
.tenant { color: #f7b731; }
.header-right { display: flex; align-items: center; gap: 14px; }
.clock { text-align: right; }
.clock-time { font-size: 24px; font-weight: 700; color: #4ea8ff; font-family: 'Consolas', monospace; letter-spacing: 1px; }
.clock-date { font-size: 11px; color: #8ea2c0; }
.live { font-size: 12px; color: #8ea2c0; display: flex; align-items: center; gap: 6px; }
.live .dot { width: 8px; height: 8px; border-radius: 50%; background: #2ed573; box-shadow: 0 0 8px #2ed573; display: inline-block; animation: pulse 1.6s infinite; }
@keyframes pulse { 0%, 100% { opacity: 1; } 50% { opacity: 0.35; } }
.kpi-row { display: grid; grid-template-columns: repeat(6, 1fr); gap: 12px; margin: 14px 0; }
.kpi { background: linear-gradient(180deg, rgba(22, 38, 64, 0.9), rgba(13, 25, 44, 0.9)); border: 1px solid rgba(78, 168, 255, 0.22); border-radius: 10px; padding: 12px 14px; position: relative; overflow: hidden; }
.kpi::after { content: ''; position: absolute; left: 0; top: 0; bottom: 0; width: 3px; background: linear-gradient(180deg, #4ea8ff, transparent); }
.kpi-label { font-size: 12px; color: #8ea2c0; }
.kpi-value { font-size: 30px; font-weight: 800; line-height: 1.25; margin-top: 4px; font-family: 'Consolas', monospace; }
.kpi-unit { font-size: 12px; font-weight: 400; margin-left: 4px; color: #8ea2c0; }
.kpi-desc { font-size: 11px; color: #7d8aa5; margin-top: 2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cmd-grid { display: grid; grid-template-columns: 350px 1fr 372px; gap: 12px; align-items: start; }
.col { display: flex; flex-direction: column; gap: 12px; min-width: 0; }
.panel-row { display: grid; grid-template-columns: 300px 1fr; gap: 12px; }
.panel { background: linear-gradient(180deg, rgba(18, 32, 54, 0.92), rgba(11, 21, 38, 0.92)); border: 1px solid rgba(78, 168, 255, 0.2); border-radius: 10px; padding: 12px 14px; min-width: 0; }
.panel-head { display: flex; align-items: center; justify-content: space-between; font-size: 14px; font-weight: 700; color: #eaf3ff; margin-bottom: 8px; padding-left: 8px; border-left: 3px solid #4ea8ff; }
.muted { font-size: 11px; color: #7d8aa5; font-weight: 400; }
.badge { font-size: 11px; color: #ffb3b3; background: rgba(255, 107, 107, 0.14); border: 1px solid rgba(255, 107, 107, 0.35); padding: 2px 8px; border-radius: 999px; font-weight: 400; }
.badge.danger { color: #fff; background: rgba(255, 82, 82, 0.75); }
.alert-list { max-height: 292px; overflow-y: auto; display: flex; flex-direction: column; gap: 8px; }
.alert-item { background: rgba(255, 183, 49, 0.07); border: 1px solid rgba(247, 183, 49, 0.22); border-left: 3px solid #f7b731; border-radius: 6px; padding: 8px 10px; }
.alert-item.severe { background: rgba(255, 82, 82, 0.09); border-color: rgba(255, 82, 82, 0.3); border-left-color: #ff5252; }
.alert-top { display: flex; align-items: center; gap: 8px; font-size: 12px; }
.level { font-size: 10px; padding: 1px 6px; border-radius: 4px; background: rgba(247, 183, 49, 0.25); color: #f7b731; }
.level.critical { background: rgba(255, 82, 82, 0.85); color: #fff; }
.device { font-weight: 700; color: #eaf3ff; }
.time { margin-left: auto; color: #7d8aa5; font-size: 11px; }
.alert-rule { font-size: 12px; color: #ffd48a; margin-top: 4px; }
.alert-msg { font-size: 11px; color: #9fb0cc; margin-top: 2px; line-height: 1.5; }
.empty { color: #6b7a96; font-size: 12px; padding: 22px 0; text-align: center; }
.chart { width: 100%; }
.order-table :deep(.el-table), .order-table :deep(.el-table tr), .order-table :deep(.el-table th.el-table__cell) { background: transparent; color: #cbd5e1; }
.order-table :deep(.el-table td.el-table__cell), .order-table :deep(.el-table th.el-table__cell) { border-bottom: 1px solid rgba(125, 138, 165, 0.16); background: transparent; }
.order-table :deep(.el-table__body tr:hover > td.el-table__cell) { background: rgba(78, 168, 255, 0.08) !important; cursor: pointer; }
.order-table :deep(.urgent-row) { --el-table-tr-bg-color: transparent; }
.order-table :deep(.el-table__inner-wrapper::before) { background: transparent; }
.o-title { font-size: 12px; color: #eaf3ff; font-weight: 600; line-height: 1.4; }
.o-sub { font-size: 11px; color: #7d8aa5; }
.tag { font-size: 10px; padding: 1px 6px; border-radius: 4px; display: inline-block; white-space: nowrap; }
.tag.u-高 { background: rgba(255, 82, 82, 0.85); color: #fff; }
.tag.u-中 { background: rgba(247, 183, 49, 0.24); color: #f7b731; }
.tag.u-低 { background: rgba(125, 138, 165, 0.25); color: #a9b6cc; }
.tag.status { background: rgba(78, 168, 255, 0.18); color: #7fc0ff; }
.tag.collab { background: rgba(247, 183, 49, 0.22); color: #f7b731; }
.tag.c-待响应 { background: rgba(247, 183, 49, 0.24); color: #f7b731; }
.tag.c-处理中 { background: rgba(78, 168, 255, 0.25); color: #7fc0ff; }
.tag.c-已完成 { background: rgba(46, 213, 115, 0.22); color: #2ed573; }
.collab-list { max-height: 268px; overflow-y: auto; display: flex; flex-direction: column; gap: 8px; }
.collab-item { background: rgba(78, 168, 255, 0.06); border: 1px solid rgba(78, 168, 255, 0.16); border-radius: 6px; padding: 8px 10px; }
.collab-top { display: flex; align-items: center; gap: 8px; font-size: 12px; }
.dept { font-weight: 700; color: #ffd48a; }
.collab-task { font-size: 12px; color: #dbe4f3; margin-top: 4px; line-height: 1.5; }
.collab-meta { font-size: 11px; color: #7d8aa5; margin-top: 2px; }
.collab-actions { display: flex; justify-content: flex-end; gap: 4px; margin-top: 2px; }
@media (max-width: 1500px) { .cmd-grid { grid-template-columns: 320px 1fr 340px; } .kpi-row { grid-template-columns: repeat(3, 1fr); } }
</style>