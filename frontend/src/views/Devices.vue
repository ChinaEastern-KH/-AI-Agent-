<template>
  <div class="page">
    <div class="panel">
      <div class="toolbar">
        <el-input v-model="query.keyword" placeholder="搜索设备名称 / 编号 / 型号" clearable style="width: 240px" @keyup.enter="search" @clear="search" />
        <el-select v-model="query.categoryId" placeholder="设备类别" clearable style="width: 160px" @change="search">
          <el-option v-for="c in categories" :key="c.id" :label="c.name" :value="c.id" />
        </el-select>
        <el-select v-model="query.status" placeholder="设备状态" clearable style="width: 130px" @change="search">
          <el-option v-for="s in STATUS_OPTIONS" :key="s" :label="s" :value="s" />
        </el-select>
        <el-button type="primary" @click="search">查询</el-button>
        <div class="spacer"></div>
        <el-button v-if="store.isAdmin" type="primary" plain @click="openCreate">+ 新增设备</el-button>
      </div>

      <el-table :data="rows" v-loading="loading" stripe>
        <el-table-column prop="deviceNo" label="设备编号" width="130" />
        <el-table-column prop="name" label="设备名称" min-width="130" />
        <el-table-column prop="categoryName" label="类别" width="120" />
        <el-table-column prop="model" label="型号" width="120" />
        <el-table-column prop="location" label="位置" width="120" />
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="STATUS_TAG[row.status] || 'info'">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="runHours" label="累计运行(h)" width="105" />
        <el-table-column prop="lastMaintenanceDate" label="上次保养" width="110" />
        <el-table-column label="操作" width="260" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="openDetail(row)">详情</el-button>
            <el-button link type="primary" @click="openQr(row)">二维码</el-button>
            <el-button v-if="store.isAdmin" link type="primary" @click="openEdit(row)">编辑</el-button>
            <el-button v-if="store.isAdmin" link type="danger" @click="remove(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>

      <div class="pagination-wrap">
        <el-pagination
          v-model:current-page="query.page"
          v-model:page-size="query.size"
          :page-sizes="[10, 20, 50]"
          :total="total"
          layout="total, sizes, prev, pager, next"
          @size-change="load"
          @current-change="load"
        />
      </div>
    </div>

    <!-- 详情抽屉 -->
    <el-drawer v-model="drawerVisible" :title="drawerTitle" size="700px">
      <div v-if="detail.device" class="detail">
        <el-descriptions :column="2" border size="small">
          <el-descriptions-item label="设备编号">{{ detail.device.deviceNo }}</el-descriptions-item>
          <el-descriptions-item label="设备名称">{{ detail.device.name }}</el-descriptions-item>
          <el-descriptions-item label="类别">{{ detail.device.categoryName }}</el-descriptions-item>
          <el-descriptions-item label="型号">{{ detail.device.model }}</el-descriptions-item>
          <el-descriptions-item label="制造商">{{ detail.device.manufacturer }}</el-descriptions-item>
          <el-descriptions-item label="位置">{{ detail.device.location }}</el-descriptions-item>
          <el-descriptions-item label="状态">
            <el-tag size="small" :type="STATUS_TAG[detail.device.status] || 'info'">{{ detail.device.status }}</el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="累计运行">{{ detail.device.runHours }} h</el-descriptions-item>
          <el-descriptions-item label="购置日期">{{ detail.device.purchaseDate }}</el-descriptions-item>
          <el-descriptions-item label="上次保养">{{ detail.device.lastMaintenanceDate }}</el-descriptions-item>
          <el-descriptions-item label="保养周期">{{ detail.device.maintenanceCycleDays }} 天</el-descriptions-item>
          <el-descriptions-item label="备注" :span="2">{{ detail.device.remark || '-' }}</el-descriptions-item>
        </el-descriptions>
        <h4 class="sub-title">最近运行参数</h4>
        <el-table :data="detail.metrics || []" size="small" border>
          <el-table-column prop="metricName" label="指标" />
          <el-table-column label="数值">
            <template #default="{ row }">
              <span :style="{ color: row.metricValue === 0 && row.metricKey === 'vibration' ? '#c0392b' : 'inherit', fontWeight: 600 }">
                {{ row.metricValue }} {{ row.unit }}
              </span>
            </template>
          </el-table-column>
          <el-table-column prop="collectedAt" label="采集时间" width="160" />
        </el-table>
        <p class="muted" style="margin-top: 10px">提示：振动为 0 或温度异常通常表示该设备处于停用 / 维修状态或存在隐患。</p>

        <template v-if="health">
          <div class="health-card">
            <div class="health-top">
              <div>
                <div class="health-score-label">设备健康分</div>
                <div class="health-score" :style="{ color: riskColor(health.risk.riskLevel) }">{{ health.risk.healthScore }}<small> / 100</small></div>
              </div>
              <div class="health-right">
                <el-tag :type="riskTagType(health.risk.riskLevel)" effect="dark">{{ health.risk.riskLevel }}</el-tag>
                <div class="muted" style="margin-top: 4px">风险分 {{ health.risk.riskScore }} · {{ health.risk.riskWindow }}</div>
              </div>
            </div>
            <div class="muted health-summary">{{ health.risk.summary }}</div>
            <div class="muted health-summary">处置建议：{{ health.risk.suggestion }}</div>
            <div class="health-stats">
              <div><b>{{ health.stats.totalOrders }}</b><span>历史工单</span></div>
              <div><b>{{ health.stats.faultCount30d }}</b><span>近30天故障</span></div>
              <div><b>{{ health.stats.avgRepairHours }}h</b><span>平均修复</span></div>
              <div><b>{{ health.stats.maintenanceRecords }}</b><span>维保记录</span></div>
            </div>
            <div class="health-p1">
              <div class="health-p1-card" v-if="health.risk.rul">
                <div class="health-p1-label">剩余使用寿命 RUL</div>
                <div class="health-p1-value">
                  {{ health.risk.rul.remainingHours }}<small> 小时 / {{ health.risk.rul.remainingDays }} 天</small>
                  <el-tag size="small" :type="rulTagType(health.risk.rul.level)" effect="plain" style="margin-left:6px">{{ health.risk.rul.level }}</el-tag>
                </div>
                <div class="muted health-p1-line">置信度 {{ health.risk.rul.confidence }} · {{ health.risk.rul.maintenanceAdvice }}</div>
                <div class="muted health-p1-line">{{ health.risk.rul.basis }}</div>
              </div>
              <div class="health-p1-card" v-if="health.risk.mlPrediction && health.risk.mlPrediction.ready">
                <div class="health-p1-label">ML 故障概率（{{ health.risk.mlPrediction.modelVersion }}）</div>
                <div class="health-p1-value">
                  24h {{ pct(health.risk.mlPrediction.probability24h) }} · 72h {{ pct(health.risk.mlPrediction.probability72h) }}
                  <el-tag size="small" :type="health.risk.mlPrediction.level === '高' ? 'danger' : health.risk.mlPrediction.level === '中' ? 'warning' : 'success'" effect="plain" style="margin-left:6px">{{ health.risk.mlPrediction.level }}风险</el-tag>
                </div>
                <div class="muted health-p1-line" v-if="health.risk.mlPrediction.topFeatures && health.risk.mlPrediction.topFeatures.length">
                  主要贡献：
                  <span v-for="t in health.risk.mlPrediction.topFeatures.slice(0, 3)" :key="t.key" style="margin-right:8px">{{ t.label }} {{ t.value }}（{{ t.contribution > 0 ? '+' : '' }}{{ t.contribution }}）</span>
                </div>
                <div class="muted health-p1-line">{{ health.risk.mlPrediction.note }}</div>
              </div>
              <div class="health-p1-card" v-if="health.risk.dataQuality">
                <div class="health-p1-label">数据质量监测</div>
                <div class="health-p1-value">
                  {{ health.risk.dataQuality.qualityLevel }}（{{ health.risk.dataQuality.score }} 分）
                  <el-tag size="small" :type="qualityTagType(health.risk.dataQuality.qualityLevel)" effect="plain" style="margin-left:6px">置信度 {{ health.risk.dataQuality.confidence }}</el-tag>
                </div>
                <div class="muted health-p1-line">
                  最近上报 {{ health.risk.dataQuality.lastReportAt || '无' }}（距今 {{ health.risk.dataQuality.ageHours ?? '—' }}h）· 近24h {{ health.risk.dataQuality.recentPoints24h }} 点 · 近72h {{ health.risk.dataQuality.recentPoints72h }} 点
                </div>
                <div v-if="health.risk.dataQuality.issues && health.risk.dataQuality.issues.length" class="health-p1-issues">
                  <el-tag v-for="(is, idx) in health.risk.dataQuality.issues" :key="idx" size="small" type="warning" effect="plain">{{ is.label }}：{{ is.detail }}</el-tag>
                </div>
                <div v-else class="muted health-p1-line">数据质量良好，无异常问题</div>
              </div>
            </div>
          </div>

          <div v-if="health.telemetry && health.telemetry.series && health.telemetry.series.length" class="health-section">
            <h4 class="sub-title">近 24 小时遥测趋势 <span class="muted" style="font-weight:400">（共 {{ health.telemetry.totalPoints }} 个时序点）</span></h4>
            <div v-for="s in health.telemetry.series" :key="s.metricKey" class="trend-card">
              <div class="trend-head">
                <span><b>{{ s.metricName }}</b> <span class="muted">{{ s.count }} 点</span></span>
                <span>
                  最新 <b>{{ s.latest }} {{ s.unit || '' }}</b>
                  <span class="muted" style="margin-left:8px">均值 {{ s.avg }} / 最高 {{ s.max }}</span>
                  <el-tag size="small" :type="Number(s.changePct) > 0 ? 'danger' : 'success'" effect="plain" style="margin-left:8px">{{ Number(s.changePct) > 0 ? '+' : '' }}{{ s.changePct }}%</el-tag>
                </span>
              </div>
              <svg class="spark" viewBox="0 0 320 80" preserveAspectRatio="none">
                <polyline :points="sparkPoints(s)" fill="none" stroke="#8c1d25" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round" />
              </svg>
              <div class="trend-foot muted">
                区间 {{ s.min }} ~ {{ s.max }} {{ s.unit || '' }}
                <template v-if="s.warnValue != null"> · 警告阈值 {{ s.warnValue }} / 严重阈值 {{ s.critValue }} {{ s.unit || '' }}</template>
                <template v-else> · 暂无匹配阈值规则</template>
              </div>
            </div>
          </div>

          <div class="health-section">
            <h4 class="sub-title">维保计划与记录 <span class="muted" style="font-weight:400">（{{ health.maintenance.dueText }}）</span></h4>
            <div class="maint-line">
              <span class="muted">上次保养 {{ health.maintenance.lastMaintenanceDate || '-' }} · 周期 {{ health.maintenance.maintenanceCycleDays || '-' }} 天 · 下次到期 {{ health.maintenance.nextDueDate || '-' }}</span>
              <el-button v-if="canMaintain" size="small" type="primary" plain @click="openMaint">登记维保记录</el-button>
            </div>
            <el-table v-if="health.maintenance.records && health.maintenance.records.length" :data="health.maintenance.records" size="small" border>
              <el-table-column prop="maintenanceType" label="类型" width="70" />
              <el-table-column prop="title" label="内容" min-width="140" show-overflow-tooltip />
              <el-table-column prop="maintenanceDate" label="日期" width="100" />
              <el-table-column prop="technicianName" label="执行人" width="80" />
              <el-table-column prop="cost" label="费用" width="72" />
            </el-table>
            <div v-else class="muted" style="font-size:12px;margin:4px 0">暂无维保记录（工单归档后会自动沉淀一条维修记录）</div>
          </div>

          <div class="health-section">
            <h4 class="sub-title">全生命周期时间线 <span class="muted" style="font-weight:400">（{{ health.timeline.length }} 条事件）</span></h4>
            <div class="timeline">
              <div v-for="(e, idx) in health.timeline" :key="idx" class="tl-item">
                <span class="tl-dot" :class="'cat-' + e.category"></span>
                <div class="tl-body">
                  <div class="tl-head">
                    <b>{{ e.title }}</b>
                    <el-tag v-if="e.tag" size="small" effect="plain" type="info">{{ e.tag }}</el-tag>
                    <span class="muted tl-time">{{ e.timeText }}</span>
                  </div>
                  <div class="muted tl-content">{{ e.content }}</div>
                </div>
              </div>
            </div>
          </div>
        </template>
      </div>
    </el-drawer>

    <!-- 二维码弹窗 -->
    <el-dialog v-model="qrVisible" :title="`设备二维码 · ${qrRow.name || ''}`" width="360px" align-center>
      <div class="qr-box">
        <img v-if="qrUrl" :src="qrUrl" alt="设备二维码" class="qr-img" />
        <div class="muted" style="margin-top: 10px">{{ qrRow.deviceNo }} · 扫码可上报故障</div>
        <div class="muted" style="margin-top: 4px">编码内容：{{ qrRow.qrCode }}</div>
      </div>
    </el-dialog>

    <!-- 新增 / 编辑 -->
    <el-dialog v-model="formVisible" :title="form.id ? '编辑设备' : '新增设备'" width="620px">
      <el-form :model="form" :rules="rules" ref="formRef" label-width="96px">
        <el-row :gutter="14">
          <el-col :span="12">
            <el-form-item label="设备编号" prop="deviceNo"><el-input v-model="form.deviceNo" /></el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="设备名称" prop="name"><el-input v-model="form.name" /></el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="设备类别" prop="categoryId">
              <el-select v-model="form.categoryId" style="width: 100%">
                <el-option v-for="c in categories" :key="c.id" :label="c.name" :value="c.id" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="状态" prop="status">
              <el-select v-model="form.status" style="width: 100%">
                <el-option v-for="s in STATUS_OPTIONS" :key="s" :label="s" :value="s" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="型号"><el-input v-model="form.model" /></el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="制造商"><el-input v-model="form.manufacturer" /></el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="位置"><el-input v-model="form.location" /></el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="购置日期">
              <el-date-picker v-model="form.purchaseDate" type="date" value-format="YYYY-MM-DD" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="累计运行(h)"><el-input-number v-model="form.runHours" :min="0" style="width: 100%" /></el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="保养周期(天)"><el-input-number v-model="form.maintenanceCycleDays" :min="1" style="width: 100%" /></el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="上次保养">
              <el-date-picker v-model="form.lastMaintenanceDate" type="date" value-format="YYYY-MM-DD" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="备注"><el-input v-model="form.remark" /></el-form-item>
          </el-col>
        </el-row>
      </el-form>
      <template #footer>
        <el-button @click="formVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save">保存</el-button>
      </template>
    </el-dialog>

    <!-- 登记维保记录 -->
    <el-dialog v-model="maintVisible" title="登记维保记录" width="520px">
      <el-form :model="maintForm" label-width="96px" size="small">
        <el-form-item label="维保类型">
          <el-select v-model="maintForm.maintenanceType" style="width: 100%">
            <el-option v-for="t in ['保养', '点检', '维修', '换件']" :key="t" :label="t" :value="t" />
          </el-select>
        </el-form-item>
        <el-form-item label="标题">
          <el-input v-model="maintForm.title" placeholder="如：季度润滑保养 / 更换空气滤芯" />
        </el-form-item>
        <el-form-item label="内容">
          <el-input v-model="maintForm.content" type="textarea" :rows="2" placeholder="维保内容、更换配件、检查结果等" />
        </el-form-item>
        <el-form-item label="维保日期">
          <el-date-picker v-model="maintForm.maintenanceDate" type="date" value-format="YYYY-MM-DD" style="width: 100%" />
        </el-form-item>
        <el-form-item label="下次到期">
          <el-date-picker v-model="maintForm.nextDueDate" type="date" value-format="YYYY-MM-DD" style="width: 100%" placeholder="可选，填写后自动更新维保周期" />
        </el-form-item>
        <el-form-item label="费用(元)">
          <el-input-number v-model="maintForm.cost" :min="0" :precision="2" style="width: 100%" />
        </el-form-item>
        <el-form-item label="停机(小时)">
          <el-input-number v-model="maintForm.downtimeHours" :min="0" :precision="1" style="width: 100%" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="maintVisible = false">取消</el-button>
        <el-button type="primary" :loading="maintSaving" @click="saveMaint">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useUserStore } from '../stores/user'
import { getDevices, getDevice, getCategories, createDevice, updateDevice, deleteDevice, getDeviceQrcode,
  getHealthProfile, addMaintenanceRecord } from '../api'

const store = useUserStore()
const STATUS_OPTIONS = ['正常', '维修中', '停用', '报废']
const STATUS_TAG = { 正常: 'success', 维修中: 'warning', 停用: 'info', 报废: 'danger' }
const canMaintain = computed(() => store.hasRole('ADMIN', 'DISPATCHER', 'ENGINEER'))
const health = ref(null)
const maintVisible = ref(false)
const maintSaving = ref(false)
const maintForm = reactive({
  maintenanceType: '保养', title: '', content: '', maintenanceDate: '', nextDueDate: '', cost: 0, downtimeHours: 0
})
function riskColor(level) {
  if (level === '紧急') return '#8c1d25'
  if (level === '高风险') return '#c0392b'
  if (level === '中风险') return '#b0741f'
  if (level === '未监控') return '#7a7a7a'
  return '#2f6b46'
}
function riskTagType(level) {
  if (level === '紧急' || level === '高风险') return 'danger'
  if (level === '中风险') return 'warning'
  if (level === '未监控') return 'info'
  return 'success'
}
function qualityTagType(level) {
  if (level === '良好') return 'success'
  if (level === '一般') return 'warning'
  if (level === '无数据') return 'info'
  return 'danger'
}
function rulTagType(level) {
  if (level === '紧急') return 'danger'
  if (level === '偏高' || level === '中') return 'warning'
  return 'success'
}
function pct(v) {
  return v == null ? '—' : (Number(v) * 100).toFixed(1) + '%'
}
function sparkPoints(s) {
  const pts = s.points || []
  if (!pts.length) return ''
  const vals = pts.map((p) => Number(p.value))
  const min = Math.min(...vals)
  const max = Math.max(...vals)
  const span = max - min || 1
  return pts.map((p, i) => {
    const x = 10 + (pts.length === 1 ? 150 : i / (pts.length - 1) * 300)
    const y = 70 - (Number(p.value) - min) / span * 56
    return `${x.toFixed(1)},${y.toFixed(1)}`
  }).join(' ')
}
function todayStr() {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}
function openMaint() {
  Object.assign(maintForm, { maintenanceType: '保养', title: '', content: '', maintenanceDate: todayStr(), nextDueDate: '', cost: 0, downtimeHours: 0 })
  maintVisible.value = true
}
async function saveMaint() {
  if (!maintForm.title.trim()) { ElMessage.warning('请填写维保标题'); return }
  maintSaving.value = true
  try {
    await addMaintenanceRecord(detail.device.id, { ...maintForm, title: maintForm.title.trim() })
    ElMessage.success('维保记录已登记，设备维保基准日期已更新')
    maintVisible.value = false
    await loadHealth(detail.device.id)
    load()
  } finally {
    maintSaving.value = false
  }
}
async function loadHealth(id) {
  try {
    health.value = await getHealthProfile(id)
  } catch (e) {
    health.value = null
  }
}

const loading = ref(false)
const rows = ref([])
const total = ref(0)
const categories = ref([])
const query = reactive({ keyword: '', categoryId: null, status: '', page: 1, size: 10 })

const drawerVisible = ref(false)
const detail = reactive({ device: null, metrics: [] })
const drawerTitle = computed(() => (detail.device ? `${detail.device.name} · ${detail.device.deviceNo}` : '设备详情'))

const qrVisible = ref(false)
const qrRow = reactive({})
const qrUrl = ref('')

const formVisible = ref(false)
const formRef = ref()
const saving = ref(false)
const emptyForm = () => ({
  id: null, deviceNo: '', name: '', categoryId: null, model: '', manufacturer: '', location: '',
  status: '正常', purchaseDate: '', runHours: 0, maintenanceCycleDays: 90, lastMaintenanceDate: '', remark: ''
})
const form = reactive(emptyForm())
const rules = {
  deviceNo: [{ required: true, message: '请输入设备编号', trigger: 'blur' }],
  name: [{ required: true, message: '请输入设备名称', trigger: 'blur' }],
  categoryId: [{ required: true, message: '请选择设备类别', trigger: 'change' }],
  status: [{ required: true, message: '请选择设备状态', trigger: 'change' }]
}

async function load() {
  loading.value = true
  try {
    const res = await getDevices({
      keyword: query.keyword || undefined,
      categoryId: query.categoryId || undefined,
      status: query.status || undefined,
      page: query.page,
      size: query.size
    })
    rows.value = res.records || []
    total.value = res.total || 0
  } finally {
    loading.value = false
  }
}

function search() {
  query.page = 1
  load()
}

async function openDetail(row) {
  detail.device = null
  detail.metrics = []
  health.value = null
  drawerVisible.value = true
  const [res] = await Promise.all([getDevice(row.id), loadHealth(row.id)])
  detail.device = res.device
  detail.metrics = res.metrics || []
}

async function openQr(row) {
  Object.assign(qrRow, row)
  qrUrl.value = ''
  qrVisible.value = true
  try {
    const blob = await getDeviceQrcode(row.id)
    if (qrUrl.value) URL.revokeObjectURL(qrUrl.value)
    qrUrl.value = URL.createObjectURL(blob)
  } catch (e) {
    ElMessage.error('二维码获取失败')
  }
}

function openCreate() {
  Object.assign(form, emptyForm())
  formVisible.value = true
}

function openEdit(row) {
  Object.assign(form, emptyForm(), row)
  formVisible.value = true
}

async function save() {
  await formRef.value.validate()
  saving.value = true
  try {
    const payload = { ...form }
    if (form.id) {
      await updateDevice(form.id, payload)
      ElMessage.success('设备已更新')
    } else {
      await createDevice(payload)
      ElMessage.success('设备已新增')
    }
    formVisible.value = false
    load()
  } finally {
    saving.value = false
  }
}

async function remove(row) {
  await ElMessageBox.confirm(`确认删除设备「${row.name}」？存在关联工单时无法删除。`, '删除确认', { type: 'warning' })
  await deleteDevice(row.id)
  ElMessage.success('已删除')
  load()
}

onMounted(async () => {
  try {
    categories.value = await getCategories()
  } catch (e) { /* ignore */ }
  load()
})
</script>

<style scoped>
.detail { display: flex; flex-direction: column; gap: 14px; }
.sub-title { margin: 6px 0 0; font-size: 14px; color: #3b312a; }
.qr-box { display: flex; flex-direction: column; align-items: center; padding: 8px 0 4px; }
.qr-img { width: 220px; height: 220px; border: 1px solid #eadfd0; border-radius: 10px; padding: 8px; background: #fff; }
.health-card { background: #fbf7ef; border: 1px solid #eadfd0; border-radius: 10px; padding: 12px 14px; display: flex; flex-direction: column; gap: 6px; }
.health-top { display: flex; justify-content: space-between; align-items: flex-start; }
.health-score-label { font-size: 12px; color: #8a7b6c; }
.health-score { font-size: 30px; font-weight: 800; line-height: 1.2; }
.health-score small { font-size: 12px; color: #9a8d7d; font-weight: 400; }
.health-right { text-align: right; font-size: 12px; }
.health-summary { font-size: 12.5px; line-height: 1.55; }
.health-stats { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin-top: 4px; }
.health-stats > div { background: #fff; border: 1px solid #efe4d3; border-radius: 8px; padding: 6px 4px; text-align: center; }
.health-stats b { display: block; font-size: 16px; color: #3b312a; }
.health-stats span { font-size: 11px; color: #8a7b6c; }
.health-p1 { display: grid; grid-template-columns: 1fr; gap: 8px; margin-top: 10px; }
.health-p1-card { background: #faf6f0; border: 1px solid #efe4d3; border-radius: 8px; padding: 9px 11px; }
.health-p1-label { font-size: 11.5px; color: #8a7b6c; margin-bottom: 3px; }
.health-p1-value { font-size: 15px; font-weight: 700; color: #3b312a; display: flex; align-items: center; flex-wrap: wrap; }
.health-p1-value small { font-size: 11.5px; font-weight: 400; color: #8a7b6c; }
.health-p1-line { font-size: 11.5px; line-height: 1.6; margin-top: 4px; }
.health-p1-issues { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 5px; }
.health-section { display: flex; flex-direction: column; gap: 8px; }
.trend-card { background: #fff; border: 1px solid #eee3d2; border-radius: 8px; padding: 8px 10px; }
.trend-head { display: flex; justify-content: space-between; gap: 8px; align-items: center; font-size: 12.5px; flex-wrap: wrap; }
.spark { width: 100%; height: 74px; background: linear-gradient(180deg, #fff8f2, #fff); border-radius: 6px; margin-top: 4px; }
.trend-foot { font-size: 11.5px; }
.maint-line { display: flex; justify-content: space-between; align-items: center; gap: 10px; font-size: 12px; }
.timeline { display: flex; flex-direction: column; gap: 0; padding-left: 4px; }
.tl-item { display: flex; gap: 10px; position: relative; padding-bottom: 12px; }
.tl-item:before { content: ''; position: absolute; left: 5px; top: 14px; bottom: 0; width: 1px; background: #e8dcc9; }
.tl-item:last-child:before { display: none; }
.tl-dot { width: 11px; height: 11px; border-radius: 50%; margin-top: 4px; flex: 0 0 auto; background: #b0741f; border: 2px solid #fff; box-shadow: 0 0 0 1px #e4d2b6; }
.tl-dot.cat-WORK_ORDER { background: #8c1d25; }
.tl-dot.cat-ALERT { background: #c0392b; }
.tl-dot.cat-RISK { background: #d97706; }
.tl-dot.cat-MAINTENANCE { background: #2f6b46; }
.tl-dot.cat-DEVICE { background: #5b6b8c; }
.tl-body { flex: 1; min-width: 0; }
.tl-head { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; font-size: 13px; }
.tl-time { font-size: 11.5px; margin-left: auto; }
.tl-content { font-size: 12px; margin-top: 2px; line-height: 1.5; word-break: break-word; }
</style>