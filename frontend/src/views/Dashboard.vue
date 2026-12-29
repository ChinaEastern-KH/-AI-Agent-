<template>
  <div class="page" v-loading="loading">
    <div class="hero">
      <div>
        <h2 class="hero-title">运维总览</h2>
        <p class="hero-sub">设备台账 · 工单闭环 · 知识库 · AI 故障诊断 —— 数据实时汇总（看板缓存 30 秒）</p>
      </div>
      <div class="hero-actions">
        <el-button v-if="store.hasRole('ADMIN', 'DISPATCHER')" type="danger" @click="$router.push('/command')">进入应急指挥大屏</el-button>
        <el-button type="primary" @click="$router.push('/work-orders')">工单管理</el-button>
        <el-button @click="load">刷新数据</el-button>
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
        <h3 class="panel-title">工单状态分布</h3>
        <div ref="statusChart" class="chart"></div>
      </div>
      <div class="panel">
        <h3 class="panel-title">近 6 个月工单趋势</h3>
        <div ref="trendChart" class="chart"></div>
      </div>
    </div>

    <div class="grid-2">
      <div class="panel">
        <h3 class="panel-title">设备类别分布</h3>
        <div ref="categoryChart" class="chart"></div>
      </div>
      <div class="panel">
        <h3 class="panel-title">故障类型 TOP 分布</h3>
        <div ref="faultChart" class="chart"></div>
      </div>
    </div>

    <div class="panel">
      <h3 class="panel-title">设备故障热力图（设备类别 × 近 6 个月上报工单量）</h3>
      <div ref="heatmapChart" class="chart" style="height: 280px"></div>
    </div>

    <div class="grid-2">
      <div class="panel">
        <h3 class="panel-title">最近工单</h3>
        <el-table :data="summary.recentOrders || []" size="small" @row-click="(row) => $router.push(`/work-orders/${row.id}`)" style="cursor: pointer">
          <el-table-column prop="orderNo" label="工单号" width="140" />
          <el-table-column prop="title" label="标题" min-width="160" show-overflow-tooltip />
          <el-table-column prop="assigneeName" label="负责人" width="80">
            <template #default="{ row }">{{ row.assigneeName || '未指派' }}</template>
          </el-table-column>
          <el-table-column label="状态" width="90">
            <template #default="{ row }">
              <el-tag size="small" :type="STATUS_TAG_TYPE[row.status] || 'info'">{{ row.status }}</el-tag>
            </template>
          </el-table-column>
        </el-table>
      </div>
      <div class="panel">
        <h3 class="panel-title">低库存备件预警</h3>
        <el-table :data="summary.lowStockParts || []" size="small" empty-text="暂无低库存备件">
          <el-table-column prop="partNo" label="编号" width="90" />
          <el-table-column prop="name" label="备件名称" min-width="140" />
          <el-table-column prop="stock" label="库存" width="70">
            <template #default="{ row }"><span style="color: #c0392b; font-weight: 700">{{ row.stock }}</span></template>
          </el-table-column>
          <el-table-column prop="safetyStock" label="安全库存" width="90" />
          <el-table-column prop="location" label="库位" width="90" />
        </el-table>
      </div>
    </div>

    <div class="panel">
      <h3 class="panel-title">未处理预警（Top 5）<span class="muted" style="font-weight: 400">—— 规则引擎每 60 秒自动评估，点击查看全部</span></h3>
      <el-table :data="summary.recentAlerts || []" size="small" empty-text="暂无未处理预警" @row-click="$router.push('/alerts')" style="cursor: pointer">
        <el-table-column prop="alertNo" label="预警编号" width="140" />
        <el-table-column prop="deviceName" label="设备" width="110" />
        <el-table-column prop="ruleName" label="规则" width="130" />
        <el-table-column label="触发值 / 阈值" width="140">
          <template #default="{ row }"><b>{{ row.metricValue ?? '-' }}{{ row.unit || '' }}</b><span class="muted"> / {{ row.threshold ?? '-' }}{{ row.unit || '' }}</span></template>
        </el-table-column>
        <el-table-column label="级别" width="76">
          <template #default="{ row }"><el-tag size="small" :type="row.level === '严重' ? 'danger' : 'warning'" effect="dark">{{ row.level }}</el-tag></template>
        </el-table-column>
        <el-table-column prop="message" label="预警内容" min-width="220" show-overflow-tooltip />
        <el-table-column prop="triggeredAt" label="触发时间" width="160" />
      </el-table>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, nextTick } from 'vue'
import * as echarts from 'echarts'
import { getDashboard } from '../api'
import { STATUS_TAG_TYPE, useUserStore } from '../stores/user'

const store = useUserStore()
const loading = ref(false)
const summary = reactive({})
const statusChart = ref()
const trendChart = ref()
const categoryChart = ref()
const faultChart = ref()
const heatmapChart = ref()
let charts = []
let resizeHandler = null

const statCards = computed(() => [
  { label: '设备总数', value: summary.deviceTotal ?? '-', unit: '台', desc: `正常 ${summary.deviceNormal ?? '-'} · 维修中 ${summary.deviceRepairing ?? '-'} · 停用 ${summary.deviceStopped ?? '-'}`, color: '#8c1d25' },
  { label: '在办工单', value: summary.orderActive ?? '-', unit: '张', desc: `待派单 ${summary.orderPending ?? '-'} · 累计 ${summary.orderTotal ?? '-'} 张`, color: '#b0741f' },
  { label: '未处理预警', value: summary.alertOpen ?? '-', unit: '条', desc: `严重 ${summary.alertSevere ?? '-'} · 警告 ${summary.alertWarning ?? '-'}`, color: '#c0392b' },
  { label: '平均修复时长 MTTR', value: summary.mttrHours ?? '-', unit: 'h', desc: '已归档工单平均维修耗时', color: '#2f6b46' },
  { label: '平均无故障时间 MTBF', value: summary.mtbfHours ?? '-', unit: 'h', desc: '总运行小时 / 已归档工单数', color: '#3a5a8c' },
  { label: '工单完成率', value: summary.completionRate ?? '-', unit: '%', desc: `已归档 ${summary.orderArchived ?? '-'} · 已取消 ${summary.orderCancelled ?? '-'}`, color: '#7a4b9c' }
])

const STATUS_COLORS = {
  待派单: '#d9534f', 待接单: '#e6a23c', 维修中: '#3a7bd5', 待验收: '#8e7cc3', 已归档: '#4f9d63', 已取消: '#a8a093'
}

function renderCharts() {
  if (!statusChart.value) return
  charts.forEach((c) => c.dispose())
  charts = []

  const c1 = echarts.init(statusChart.value)
  c1.setOption({
    tooltip: { trigger: 'item' },
    legend: { bottom: 0, textStyle: { fontSize: 12 } },
    series: [{
      type: 'pie', radius: ['46%', '72%'], center: ['50%', '44%'],
      label: { formatter: '{b}\n{c}', fontSize: 11 },
      data: (summary.statusDistribution || []).map((d) => ({ name: d.name, value: d.value, itemStyle: { color: STATUS_COLORS[d.name] || '#999' } }))
    }]
  })
  charts.push(c1)

  const c2 = echarts.init(trendChart.value)
  const trend = summary.trend || []
  c2.setOption({
    tooltip: { trigger: 'axis' },
    legend: { bottom: 0 },
    grid: { left: 36, right: 18, top: 26, bottom: 40 },
    xAxis: { type: 'category', data: trend.map((t) => t.month) },
    yAxis: { type: 'value', minInterval: 1 },
    series: [
      { name: '新建工单', type: 'bar', barWidth: 16, itemStyle: { color: '#c4553f', borderRadius: [4, 4, 0, 0] }, data: trend.map((t) => t.created) },
      { name: '归档工单', type: 'bar', barWidth: 16, itemStyle: { color: '#4f9d63', borderRadius: [4, 4, 0, 0] }, data: trend.map((t) => t.archived) },
      { name: '新建趋势', type: 'line', smooth: true, symbolSize: 6, lineStyle: { color: '#c4553f' }, itemStyle: { color: '#c4553f' }, data: trend.map((t) => t.created) }
    ]
  })
  charts.push(c2)

  const c3 = echarts.init(categoryChart.value)
  const cats = summary.categoryDistribution || []
  c3.setOption({
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    grid: { left: 96, right: 24, top: 12, bottom: 24 },
    xAxis: { type: 'value', minInterval: 1 },
    yAxis: { type: 'category', inverse: true, data: cats.map((c) => c.name), axisLabel: { fontSize: 11 } },
    series: [{
      type: 'bar', barWidth: 14,
      itemStyle: { color: new echarts.graphic.LinearGradient(0, 0, 1, 0, [{ offset: 0, color: '#8c1d25' }, { offset: 1, color: '#c99a4b' }]), borderRadius: [0, 6, 6, 0] },
      label: { show: true, position: 'right', fontSize: 11 },
      data: cats.map((c) => c.value)
    }]
  })
  charts.push(c3)

  const c4 = echarts.init(faultChart.value)
  const faults = summary.faultDistribution || []
  c4.setOption({
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    grid: { left: 96, right: 24, top: 12, bottom: 24 },
    xAxis: { type: 'value', minInterval: 1 },
    yAxis: { type: 'category', inverse: true, data: faults.map((f) => f.name), axisLabel: { fontSize: 11 } },
    series: [{
      type: 'bar', barWidth: 14,
      itemStyle: { color: '#3a5a8c', borderRadius: [0, 6, 6, 0] },
      label: { show: true, position: 'right', fontSize: 11 },
      data: faults.map((f) => f.value)
    }]
  })
  charts.push(c4)

  if (heatmapChart.value) {
    const hm = summary.faultHeatmap || { categories: [], months: [], data: [] }
    const maxVal = Math.max(1, ...(hm.data || []).map((d) => Number(d[2] || 0)))
    const c5 = echarts.init(heatmapChart.value)
    c5.setOption({
      tooltip: {
        position: 'top',
        formatter: (p) => `${hm.categories[p.data[0]]}<br/>${hm.months[p.data[1]]}：故障工单 <b>${p.data[2]}</b> 单`
      },
      grid: { left: 110, right: 60, top: 20, bottom: 60 },
      xAxis: { type: 'category', data: hm.months, splitArea: { show: true } },
      yAxis: { type: 'category', data: hm.categories, splitArea: { show: true }, axisLabel: { fontSize: 12 } },
      visualMap: {
        min: 0, max: maxVal, calculable: true, orient: 'vertical', right: 8, top: 'center',
        inRange: { color: ['#fdf6ec', '#f3c78b', '#d96b3b', '#8c1d25'] }
      },
      series: [{
        name: '故障工单数', type: 'heatmap',
        data: hm.data || [],
        label: { show: true, fontSize: 11 },
        emphasis: { itemStyle: { shadowBlur: 8, shadowColor: 'rgba(0,0,0,0.25)' } }
      }]
    })
    charts.push(c5)
  }
}

async function load() {
  loading.value = true
  try {
    const data = await getDashboard()
    Object.keys(summary).forEach((k) => delete summary[k])
    Object.assign(summary, data)
    await nextTick()
    renderCharts()
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  load()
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
.hero-actions .el-button:not(.el-button--primary) { background: rgba(255, 255, 255, 0.12); border-color: rgba(255, 255, 255, 0.4); color: #fff; }
.stat-grid { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: 14px; }
.stat-card { background: #fff; border-radius: 12px; padding: 16px 18px; border: 1px solid rgba(218, 207, 195, 0.6); box-shadow: 0 2px 10px rgba(60, 40, 20, 0.05); }
.stat-label { font-size: 12.5px; color: var(--cup-muted); }
.stat-value { font-size: 28px; font-weight: 800; margin: 6px 0 4px; line-height: 1.1; }
.stat-unit { font-size: 13px; font-weight: 500; margin-left: 4px; color: var(--cup-muted); }
.stat-desc { font-size: 11.5px; color: #94887c; line-height: 1.5; }
.grid-2 { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.chart { width: 100%; height: 250px; }
@media (max-width: 1280px) {
  .stat-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .grid-2 { grid-template-columns: 1fr; }
}
</style>