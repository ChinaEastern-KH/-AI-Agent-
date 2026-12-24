<template>
  <div class="page" v-loading="loading">
    <div class="hero">
      <div>
        <h2 class="hero-title">绩效统计</h2>
        <p class="hero-sub">按维修工程师聚合工单处理效率：完成率 · 平均维修工时 · 平均响应时长（上报→接单） · 平均闭环时长（上报→归档） · 8 小时内完成率</p>
      </div>
      <div class="hero-actions">
        <el-button type="primary" @click="load">刷新数据</el-button>
      </div>
    </div>

    <div class="stat-grid">
      <div class="stat-card" v-for="s in statCards" :key="s.label">
        <div class="stat-label">{{ s.label }}</div>
        <div class="stat-value" :style="{ color: s.color }">{{ s.value }}<span class="stat-unit">{{ s.unit }}</span></div>
        <div class="stat-desc">{{ s.desc }}</div>
      </div>
    </div>

    <div class="grid-2">
      <div class="panel">
        <h3 class="panel-title">近 6 个月工程师归档工单</h3>
        <div ref="trendChart" class="chart"></div>
      </div>
      <div class="panel">
        <h3 class="panel-title">工程师平均处理时长对比（小时）</h3>
        <div ref="durationChart" class="chart"></div>
      </div>
    </div>

    <div class="panel">
      <h3 class="panel-title">工程师绩效明细</h3>
      <el-table :data="data.engineers || []" stripe>
        <el-table-column prop="name" label="工程师" width="90" />
        <el-table-column prop="assigned" label="被派单" width="80" />
        <el-table-column prop="archived" label="已归档" width="80" />
        <el-table-column prop="active" label="在办" width="70" />
        <el-table-column label="完成率" width="90">
          <template #default="{ row }"><b>{{ row.completionRate }}%</b></template>
        </el-table-column>
        <el-table-column label="平均维修工时" width="112">
          <template #default="{ row }">{{ row.avgRepairHours }} h</template>
        </el-table-column>
        <el-table-column label="累计维修工时" width="112">
          <template #default="{ row }">{{ row.totalRepairHours }} h</template>
        </el-table-column>
        <el-table-column label="平均响应时长" width="112">
          <template #default="{ row }">{{ row.avgResponseHours }} h</template>
        </el-table-column>
        <el-table-column label="平均闭环时长" width="112">
          <template #default="{ row }">{{ row.avgResolveHours }} h</template>
        </el-table-column>
        <el-table-column label="满意度均分" width="110">
          <template #default="{ row }">
            <span v-if="row.ratedCount"><b style="color: #b0741f">{{ row.avgSatisfaction }}</b> 星 <span class="muted">({{ row.ratedCount }})</span></span>
            <span v-else class="muted">暂无评价</span>
          </template>
        </el-table-column>
        <el-table-column label="8h 内完成率" width="106">
          <template #default="{ row }">
            <el-tag size="small" :type="row.onTimeRate >= 90 ? 'success' : row.onTimeRate >= 70 ? 'warning' : 'danger'" effect="plain">{{ row.onTimeRate }}%</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="紧急 / 中 / 低" width="130">
          <template #default="{ row }">{{ row.byUrgency?.高 ?? 0 }} / {{ row.byUrgency?.中 ?? 0 }} / {{ row.byUrgency?.低 ?? 0 }}</template>
        </el-table-column>
        <el-table-column label="近 6 月归档" min-width="180">
          <template #default="{ row }">
            <span class="month-chips">
              <span v-for="m in monthList" :key="m" class="month-chip">{{ m.slice(5) }}月 {{ row.byMonth?.[m] ?? 0 }}</span>
            </span>
          </template>
        </el-table-column>
      </el-table>
      <p class="muted" style="margin: 10px 0 0">
        口径说明：已取消工单不计入；完成率 = 已归档 / 被派单；响应时长 = 接单时间 − 上报时间；闭环时长 = 归档时间 − 上报时间；8 小时内完成率 = 接单到提交维修结果 ≤ 8 小时的归档工单占比。
      </p>
    </div>

    <div class="panel">
      <h3 class="panel-title">
        数据库定期自动备份
        <span class="muted" style="font-weight: 400">—— 每日 02:30 自动执行，保留最近 {{ backups.config?.retention ?? 14 }} 份，支持手动立即备份</span>
        <el-button v-if="store.isAdmin" size="small" type="primary" style="float: right" :loading="backingUp" @click="doBackup">立即备份数据库</el-button>
      </h3>
      <el-table :data="backups.files || []" size="small" max-height="220" empty-text="暂无备份文件">
        <el-table-column prop="fileName" label="备份文件名" min-width="240" />
        <el-table-column label="文件大小" width="120">
          <template #default="{ row }">{{ (row.sizeBytes / 1024).toFixed(1) }} KB</template>
        </el-table-column>
        <el-table-column label="备份方式" width="130">
          <template #default="{ row }"><el-tag size="small" type="success" effect="plain">{{ row.mode || 'mysqldump' }}</el-tag></template>
        </el-table-column>
        <el-table-column prop="createdAt" label="创建时间" width="170" />
      </el-table>
    </div>

    <div class="panel">
      <h3 class="panel-title">故障类型 TOP 分布（已归档工单）</h3>
      <div ref="faultChart" class="chart" style="height: 230px"></div>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import * as echarts from 'echarts'
import { getPerformanceStats, getBackups, createBackupNow } from '../api'
import { useUserStore } from '../stores/user'
import { ElMessage } from 'element-plus'

const store = useUserStore()
const backups = reactive({ config: {}, files: [] })
const backingUp = ref(false)

async function loadBackups() {
  try {
    const b = await getBackups()
    Object.assign(backups, b)
  } catch (e) { /* ignore */ }
}

async function doBackup() {
  backingUp.value = true
  try {
    const res = await createBackupNow()
    ElMessage.success(`备份成功：${res.fileName}（${res.mode}）`)
    await loadBackups()
  } finally {
    backingUp.value = false
  }
}

const loading = ref(false)
const data = reactive({ overview: {}, engineers: [], monthly: [], topFaults: [] })
const trendChart = ref()
const durationChart = ref()
const faultChart = ref()
let charts = []
let resizeHandler = null

const PALETTE = ['#8c1d25', '#c99a4b', '#3a5a8c', '#4f9d63', '#7a4b9c', '#b0741f']

const statCards = computed(() => {
  const o = data.overview || {}
  return [
    { label: '统计工单', value: o.orderTotal ?? '-', unit: '张', desc: `已取消不计入 · 在办 ${o.orderActive ?? '-'} 张`, color: '#3a5a8c' },
    { label: '已归档工单', value: o.orderArchived ?? '-', unit: '张', desc: `整体完成率 ${o.completionRate ?? '-'}%`, color: '#2f6b46' },
    { label: '平均维修工时', value: o.avgRepairHours ?? '-', unit: 'h', desc: '已归档工单 repair_hours 均值', color: '#8c1d25' },
    { label: '平均响应时长', value: o.avgResponseHours ?? '-', unit: 'h', desc: '上报 → 接单', color: '#b0741f' },
    { label: '平均闭环时长', value: o.avgResolveHours ?? '-', unit: 'h', desc: '上报 → 验收归档', color: '#7a4b9c' },
    { label: '8 小时内完成率', value: o.onTimeRate ?? '-', unit: '%', desc: `覆盖 ${o.engineerCount ?? '-'} 名维修工程师`, color: '#2f6b46' },
    { label: '平均满意度', value: o.ratedCount ? o.avgSatisfaction : '-', unit: o.ratedCount ? '分' : '', desc: `已评价 ${o.ratedCount ?? 0} 单 · 评价率 ${o.satisfactionRate ?? 0}%`, color: '#b0741f' }
  ]
})

const monthList = computed(() => (data.monthly || []).map((m) => m.month))

function renderCharts() {
  if (!trendChart.value) return
  charts.forEach((c) => c.dispose())
  charts = []
  const engineers = data.engineers || []
  const monthly = data.monthly || []

  const c1 = echarts.init(trendChart.value)
  c1.setOption({
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    legend: { bottom: 0, textStyle: { fontSize: 12 } },
    grid: { left: 36, right: 18, top: 24, bottom: 44 },
    xAxis: { type: 'category', data: monthly.map((m) => m.month) },
    yAxis: { type: 'value', minInterval: 1 },
    series: engineers.map((e, i) => ({
      name: e.name,
      type: 'bar',
      stack: '归档',
      barWidth: 18,
      itemStyle: { color: PALETTE[i % PALETTE.length], borderRadius: i === engineers.length - 1 ? [4, 4, 0, 0] : 0 },
      data: monthly.map((m) => m[e.name] ?? 0)
    }))
  })
  charts.push(c1)

  const c2 = echarts.init(durationChart.value)
  c2.setOption({
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    legend: { bottom: 0, textStyle: { fontSize: 12 } },
    grid: { left: 40, right: 18, top: 24, bottom: 44 },
    xAxis: { type: 'category', data: ['平均维修工时', '平均响应时长', '平均闭环时长'] },
    yAxis: { type: 'value', name: 'h' },
    series: engineers.map((e, i) => ({
      name: e.name,
      type: 'bar',
      barWidth: 20,
      itemStyle: { color: PALETTE[i % PALETTE.length], borderRadius: [4, 4, 0, 0] },
      label: { show: true, position: 'top', fontSize: 11 },
      data: [e.avgRepairHours, e.avgResponseHours, e.avgResolveHours]
    }))
  })
  charts.push(c2)

  const c3 = echarts.init(faultChart.value)
  const faults = data.topFaults || []
  c3.setOption({
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    grid: { left: 96, right: 30, top: 10, bottom: 24 },
    xAxis: { type: 'value', minInterval: 1 },
    yAxis: { type: 'category', inverse: true, data: faults.map((f) => f.name), axisLabel: { fontSize: 11 } },
    series: [{
      type: 'bar',
      barWidth: 14,
      itemStyle: { color: new echarts.graphic.LinearGradient(0, 0, 1, 0, [{ offset: 0, color: '#8c1d25' }, { offset: 1, color: '#c99a4b' }]), borderRadius: [0, 6, 6, 0] },
      label: { show: true, position: 'right', fontSize: 11 },
      data: faults.map((f) => f.value)
    }]
  })
  charts.push(c3)
}

async function load() {
  loading.value = true
  try {
    const res = await getPerformanceStats()
    Object.keys(data).forEach((k) => delete data[k])
    Object.assign(data, res)
    await nextTick()
    renderCharts()
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  load()
  loadBackups()
  resizeHandler = () => charts.forEach((c) => c.resize())
  window.addEventListener('resize', resizeHandler)
})
onBeforeUnmount(() => {
  window.removeEventListener('resize', resizeHandler)
  charts.forEach((c) => c.dispose())
})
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
.stat-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 14px; }
.stat-card { background: #fff; border-radius: 12px; padding: 16px 18px; border: 1px solid rgba(218, 207, 195, 0.6); box-shadow: 0 2px 10px rgba(60, 40, 20, 0.05); }
.stat-label { font-size: 12.5px; color: var(--cup-muted); }
.stat-value { font-size: 28px; font-weight: 800; margin: 6px 0 4px; line-height: 1.1; }
.stat-unit { font-size: 13px; font-weight: 500; margin-left: 4px; color: var(--cup-muted); }
.stat-desc { font-size: 11.5px; color: #94887c; line-height: 1.5; }
.grid-2 { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.chart { width: 100%; height: 260px; }
.month-chips { display: flex; flex-wrap: wrap; gap: 4px; }
.month-chip { font-size: 11px; background: #faf3e8; border: 1px solid #e3c99c; color: #7a5420; border-radius: 4px; padding: 1px 5px; }
@media (max-width: 1280px) {
  .stat-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .grid-2 { grid-template-columns: 1fr; }
}
</style>