<template>
  <div class="page workbench" v-loading="loading">
    <div class="hero">
      <div class="hero-main">
        <div class="role-badge">{{ data.roleName || '工作台' }}</div>
        <h2 class="hero-title">我的运维工作台</h2>
        <p class="hero-sub">{{ data.greeting || '正在加载当前角色的待办与指标…' }}</p>
      </div>
      <div class="hero-actions">
        <div v-if="data.generatedAt" class="update-time">更新于 {{ data.generatedAt }}</div>
        <el-button @click="load">刷新工作台</el-button>
      </div>
    </div>

    <div class="quick-grid">
      <div
        v-for="a in data.quickActions || []"
        :key="a.key"
        class="quick-card"
        :class="a.theme"
        @click="$router.push(a.path)"
      >
        <div class="quick-title">{{ a.label }}</div>
        <div class="quick-desc">{{ a.desc }}</div>
        <div class="quick-go">进入 →</div>
      </div>
    </div>

    <div class="stat-grid" :class="{ six: (data.stats || []).length > 4 }">
      <div class="stat-card" v-for="s in data.stats || []" :key="s.key">
        <div class="stat-label">{{ s.label }}</div>
        <div class="stat-value">{{ s.value }}<span class="stat-unit">{{ s.unit }}</span></div>
        <div class="stat-desc">{{ s.hint }}</div>
      </div>
    </div>

    <div v-if="riskSummary && (riskSummary.highOrCritical > 0 || riskSummary.openAlerts > 0)" class="risk-banner">
      <div class="risk-banner-head">
        <div class="risk-banner-title">
          <span class="risk-pill">风险预测提醒</span>
          <span>持续监控 {{ riskSummary.monitored || 0 }} 台设备，高风险/紧急 <b>{{ riskSummary.highOrCritical || 0 }}</b> 台，待处理风险提醒 <b>{{ riskSummary.openAlerts || 0 }}</b> 条</span>
        </div>
        <el-button link type="primary" @click="goRisk">查看风险预测 →</el-button>
      </div>
      <div class="risk-banner-list">
        <div v-for="r in topRiskDevices" :key="r.deviceId" class="risk-chip" @click="goRisk">
          <el-tag size="small" type="danger" :effect="r.riskLevel === '紧急' ? 'dark' : 'light'">{{ r.riskLevel }}</el-tag>
          <b>{{ r.name }}</b>
          <span class="risk-chip-score">{{ r.riskScore }} 分</span>
          <span class="risk-chip-desc">{{ r.summary }}</span>
        </div>
      </div>
    </div>

    <div class="wb-grid">
      <div class="todo-column">
        <div v-for="g in data.todoGroups || []" :key="g.key" class="panel todo-panel">
          <div class="panel-head">
            <div>
              <h3 class="panel-title" style="margin: 0">{{ g.title }} <span class="count-pill">{{ g.count }}</span></h3>
              <div class="panel-sub">{{ g.subtitle }}</div>
            </div>
            <el-button link type="primary" @click="$router.push(g.path)">查看全部 →</el-button>
          </div>

          <div v-if="!g.items || !g.items.length" class="empty-todo">
            <span class="empty-dot">✓</span> 当前没有需要处理的{{ g.title }}
          </div>

          <div v-else class="todo-list">
            <div
              v-for="item in g.items"
              :key="`${g.key}-${item.id || item.alertNo}`"
              class="todo-item"
              :class="{ overdue: item.overdue }"
              @click="$router.push(item.path || `/work-orders/${item.id}`)"
            >
              <div class="todo-main">
                <div class="todo-top">
                  <span v-if="item.orderNo" class="order-no">{{ item.orderNo }}</span>
                  <span v-if="item.alertNo" class="order-no">{{ item.alertNo }}</span>
                  <b class="todo-title">{{ item.title }}</b>
                  <el-tag v-if="item.status" size="small" :type="STATUS_TAG_TYPE[item.status] || 'info'">{{ item.status }}</el-tag>
                  <el-tag v-else-if="item.tag" size="small" :type="item.tagType || 'info'">{{ item.tag }}</el-tag>
                  <el-tag v-if="item.urgency" size="small" effect="plain" :type="URGENCY_TAG_TYPE[item.urgency] || 'info'">{{ item.urgency }}</el-tag>
                  <span v-if="item.overdue" class="overdue-flag">超时</span>
                </div>
                <div class="todo-meta">
                  <span v-if="item.deviceName">设备：{{ item.deviceName }}</span>
                  <span v-if="item.reporterName">上报人：{{ item.reporterName }}</span>
                  <span v-if="item.assigneeName">负责人：{{ item.assigneeName }}</span>
                  <span v-if="item.subtitle">{{ item.subtitle }}</span>
                  <span v-if="item.createdAt">{{ item.createdAt }}</span>
                  <span v-if="item.ageHours != null && item.status && item.status !== '已归档'">已等待 {{ item.ageHours }} 小时</span>
                </div>
              </div>
              <div class="todo-side">
                <span class="todo-action">{{ item.actionLabel || '查看' }} →</span>
              </div>
            </div>
          </div>
        </div>
      </div>

      <div class="watch-column">
        <div class="panel watch-panel">
          <div class="panel-head">
            <div>
              <h3 class="panel-title" style="margin: 0">{{ data.watchTitle || '重点关注' }}</h3>
              <div class="panel-sub">结合当前角色职责自动筛选</div>
            </div>
          </div>
          <div v-if="!data.watchList || !data.watchList.length" class="empty-todo">
            <span class="empty-dot">✓</span> 暂无需要关注的异常
          </div>
          <div v-else class="watch-list">
            <div v-for="w in data.watchList" :key="`${w.id}-${w.userId || ''}`" class="watch-item" @click="$router.push(w.path || '/devices')">
              <template v-if="data.watchType === 'load'">
                <div class="watch-head">
                  <b>{{ w.name }}</b>
                  <el-tag size="small" :type="w.activeCount >= 4 ? 'danger' : (w.activeCount >= 2 ? 'warning' : 'success')">{{ w.loadLabel }} · 在办 {{ w.activeCount }}</el-tag>
                </div>
                <div class="load-bar"><div class="load-fill" :style="{ width: w.loadPercent + '%' }"></div></div>
                <div class="watch-sub">待接单 {{ w.waitAccept }} · 维修中 {{ w.repairing }} · 工号 {{ w.workerNo || '-' }}</div>
              </template>
              <template v-else>
                <div class="watch-head">
                  <b>{{ w.title }}</b>
                  <el-tag size="small" :type="w.tagType || 'info'">{{ w.tag }}</el-tag>
                </div>
                <div class="watch-sub">{{ w.subtitle }}</div>
              </template>
            </div>
          </div>
        </div>

        <div class="panel duty-panel">
          <h3 class="panel-title">当前角色职责</h3>
          <ul class="duty-list">
            <li v-for="d in dutyList" :key="d">{{ d }}</li>
          </ul>
          <div class="role-tip">不同角色登录后，本页指标、待办、快捷入口和数据范围自动切换；工单列表与详情接口也按角色做了数据隔离。</div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { getWorkbenchOverview, getRiskOverview } from '../api'
import { STATUS_TAG_TYPE, URGENCY_TAG_TYPE } from '../stores/user'

const router = useRouter()
const loading = ref(false)
const data = reactive({})
const riskData = reactive({ summary: {}, devices: [] })
const riskSummary = computed(() => riskData.summary || {})
const topRiskDevices = computed(() => (riskData.devices || []).filter((d) => Number(d.riskScore) >= 55).slice(0, 3))
function goRisk() {
  if (data.role === 'OPERATOR') router.push('/devices')
  else router.push('/alerts')
}

const dutyList = computed(() => {
  switch (data.role) {
    case 'ADMIN':
      return ['维护用户、角色与租户，保证账号权限边界清晰', '管理设备台账、备件库存与知识库文档', '跟踪全厂工单、预警与低库存，兜底处理跨角色事项']
    case 'DISPATCHER':
      return ['盯待派单池，结合工程师负载进行派单或一键智能派单', '对维修完成工单进行验收归档，恢复设备状态', '处置设备预警，协调跨部门协作与应急指挥']
    case 'ENGINEER':
      return ['确认调度指派并及时接单，避免响应超时', '现场维修并提交维修结果、工时与备件消耗', '维修前可调用 AI 故障诊断与知识库辅助排查']
    default:
      return ['发现设备异常时选择设备上报故障，跟踪处理进度', '维修归档后对服务进行满意度评价', '可查看设备状态，并使用 AI 进行故障自查']
  }
})

async function load() {
  loading.value = true
  try {
    const [res, riskRes] = await Promise.all([
      getWorkbenchOverview(),
      getRiskOverview().catch(() => null)
    ])
    Object.keys(data).forEach((k) => delete data[k])
    Object.assign(data, res || {})
    if (riskRes) {
      riskData.summary = riskRes.summary || {}
      riskData.devices = riskRes.devices || []
    }
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.workbench { display: flex; flex-direction: column; gap: 14px; }
.hero {
  display: flex; justify-content: space-between; align-items: center; gap: 16px; flex-wrap: wrap;
  background: linear-gradient(110deg, #5b141b 0%, #8c1d25 55%, #a9792f 130%);
  color: #fff; border-radius: 14px; padding: 22px 26px;
  box-shadow: 0 8px 24px rgba(91, 20, 27, 0.25);
}
.hero-main { max-width: 820px; }
.role-badge { display: inline-block; font-size: 12px; padding: 3px 10px; border-radius: 999px; background: rgba(255, 255, 255, 0.18); border: 1px solid rgba(255, 255, 255, 0.32); margin-bottom: 8px; }
.hero-title { margin: 0; font-size: 22px; letter-spacing: 1px; }
.hero-sub { margin: 8px 0 0; font-size: 13px; color: #f1e0cf; line-height: 1.6; }
.hero-actions { display: flex; align-items: center; gap: 12px; }
.update-time { font-size: 12px; color: #ead7c6; }
.hero-actions .el-button { background: rgba(255, 255, 255, 0.14); border-color: rgba(255, 255, 255, 0.4); color: #fff; }
.risk-banner { background: #fff7f4; border: 1px solid #efc9c1; border-radius: 12px; padding: 12px 16px; }
.risk-banner-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; }
.risk-banner-title { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; font-size: 12.5px; color: #6b4a44; }
.risk-banner-title b { color: #b32c22; font-size: 14px; }
.risk-pill { font-size: 11.5px; font-weight: 700; color: #fff; background: #b32c22; padding: 3px 9px; border-radius: 999px; letter-spacing: 0.5px; }
.risk-banner-list { display: flex; flex-direction: column; gap: 6px; margin-top: 8px; }
.risk-chip { display: flex; align-items: center; gap: 8px; cursor: pointer; padding: 6px 10px; background: #fff; border: 1px solid #f1dcd5; border-radius: 8px; font-size: 12.5px; }
.risk-chip:hover { border-color: #e2aaa0; }
.risk-chip b { white-space: nowrap; color: #2f2a24; }
.risk-chip-score { color: #b32c22; font-weight: 700; white-space: nowrap; }
.risk-chip-desc { color: #7a645e; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; flex: 1; }

.quick-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
.quick-card {
  background: #fff; border-radius: 12px; padding: 14px 16px; border: 1px solid rgba(218, 207, 195, 0.7);
  cursor: pointer; transition: transform 0.15s, box-shadow 0.15s; position: relative; overflow: hidden;
}
.quick-card::before { content: ''; position: absolute; left: 0; top: 0; bottom: 0; width: 4px; background: #c99a4b; }
.quick-card.primary::before { background: #8c1d25; }
.quick-card.danger::before { background: #c0392b; }
.quick-card:hover { transform: translateY(-2px); box-shadow: 0 8px 18px rgba(60, 40, 20, 0.12); }
.quick-title { font-size: 15px; font-weight: 700; color: #2b211b; }
.quick-desc { font-size: 12px; color: #8a7c70; margin: 5px 0 10px; line-height: 1.5; min-height: 34px; }
.quick-go { font-size: 12px; color: #8c1d25; font-weight: 600; }

.stat-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
.stat-grid.six { grid-template-columns: repeat(6, minmax(0, 1fr)); }
.stat-card { background: #fff; border-radius: 12px; padding: 15px 16px; border: 1px solid rgba(218, 207, 195, 0.6); box-shadow: 0 2px 10px rgba(60, 40, 20, 0.05); }
.stat-label { font-size: 12.5px; color: var(--cup-muted); }
.stat-value { font-size: 27px; font-weight: 800; margin: 6px 0 4px; line-height: 1.1; color: #8c1d25; }
.stat-unit { font-size: 13px; font-weight: 500; margin-left: 4px; color: var(--cup-muted); }
.stat-desc { font-size: 11.5px; color: #94887c; line-height: 1.5; }

.wb-grid { display: grid; grid-template-columns: minmax(0, 1fr) 330px; gap: 14px; align-items: start; }
.todo-column { display: flex; flex-direction: column; gap: 14px; }
.panel-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; margin-bottom: 10px; }
.panel-sub { font-size: 12px; color: #94887c; margin-top: 4px; }
.count-pill { display: inline-block; min-width: 20px; text-align: center; font-size: 12px; background: #f6e9d6; color: #8c1d25; border-radius: 999px; padding: 1px 6px; margin-left: 4px; vertical-align: middle; }
.empty-todo { padding: 20px 12px; text-align: center; color: #8a7c70; font-size: 13px; background: #faf7f2; border-radius: 8px; }
.empty-dot { color: #4f9d63; font-weight: 800; margin-right: 4px; }
.todo-list { display: flex; flex-direction: column; gap: 8px; }
.todo-item { display: flex; justify-content: space-between; gap: 14px; padding: 12px 14px; border-radius: 10px; background: #faf7f2; border: 1px solid transparent; cursor: pointer; transition: border-color 0.15s, background 0.15s; }
.todo-item:hover { border-color: #e3c99c; background: #fdf9f2; }
.todo-item.overdue { border-left: 4px solid #c0392b; }
.todo-main { min-width: 0; flex: 1; }
.todo-top { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }
.order-no { font-size: 12px; color: #8c1d25; font-weight: 700; background: #f6e9d6; padding: 2px 6px; border-radius: 4px; }
.todo-title { font-size: 13.5px; color: #2b211b; }
.todo-meta { display: flex; flex-wrap: wrap; gap: 4px 14px; margin-top: 6px; font-size: 12px; color: #8a7c70; }
.overdue-flag { font-size: 11px; color: #fff; background: #c0392b; border-radius: 4px; padding: 1px 5px; }
.todo-side { display: flex; align-items: center; flex-shrink: 0; }
.todo-action { font-size: 12px; color: #8c1d25; white-space: nowrap; font-weight: 600; }

.watch-column { display: flex; flex-direction: column; gap: 14px; }
.watch-list { display: flex; flex-direction: column; gap: 8px; }
.watch-item { padding: 10px 12px; border-radius: 9px; background: #faf7f2; cursor: pointer; border: 1px solid transparent; }
.watch-item:hover { border-color: #e3c99c; }
.watch-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; font-size: 13px; }
.watch-sub { font-size: 11.5px; color: #8a7c70; margin-top: 5px; line-height: 1.5; }
.load-bar { height: 6px; border-radius: 999px; background: #eadfd0; margin-top: 8px; overflow: hidden; }
.load-fill { height: 100%; background: linear-gradient(90deg, #4f9d63, #c99a4b, #c0392b); border-radius: 999px; }
.duty-list { margin: 8px 0 0; padding-left: 18px; color: #4d4239; font-size: 12.5px; line-height: 1.85; }
.role-tip { margin-top: 12px; padding: 9px 10px; background: #eef3fa; color: #3a5a8c; border-radius: 8px; font-size: 12px; line-height: 1.6; }

@media (max-width: 1280px) {
  .quick-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .stat-grid, .stat-grid.six { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .wb-grid { grid-template-columns: 1fr; }
}
</style>
