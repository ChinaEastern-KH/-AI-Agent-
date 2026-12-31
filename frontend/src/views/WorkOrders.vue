<template>
  <div class="page">
    <div class="panel">
      <div class="toolbar">
        <el-input v-model="query.keyword" placeholder="搜索工单号 / 标题 / 故障现象" clearable style="width: 240px" @keyup.enter="search" @clear="search" />
        <el-select v-model="query.status" placeholder="工单状态" clearable style="width: 130px" @change="search">
          <el-option v-for="s in STATUS_OPTIONS" :key="s" :label="s" :value="s" />
        </el-select>
        <el-select v-model="query.urgency" placeholder="紧急程度" clearable style="width: 110px" @change="search">
          <el-option label="高" value="高" />
          <el-option label="中" value="中" />
          <el-option label="低" value="低" />
        </el-select>
        <el-select v-if="store.isEngineer" v-model="query.scope" placeholder="范围" clearable style="width: 140px" @change="search">
          <el-option label="指派给我的" value="assigned" />
          <el-option label="我上报的" value="reported" />
        </el-select>
        <el-button type="primary" @click="search">查询</el-button>
        <div class="spacer"></div>
        <el-button type="primary" @click="openCreate">+ 上报故障</el-button>
      </div>

      <el-table :data="rows" v-loading="loading" stripe @row-click="(row) => $router.push(`/work-orders/${row.id}`)" style="cursor: pointer">
        <el-table-column prop="orderNo" label="工单号" width="140" />
        <el-table-column label="标题" min-width="200" show-overflow-tooltip>
          <template #default="{ row }">
            <el-tag v-if="row.sourceType && row.sourceType !== '报修'" size="small" type="danger" effect="plain" style="margin-right: 6px">{{ row.sourceType === 'RISK_ALERT' ? '预防性检修' : row.sourceType }}</el-tag>
            <span>{{ row.title }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="deviceName" label="设备" min-width="110" />
        <el-table-column prop="faultType" label="故障类型" width="110" />
        <el-table-column label="紧急度" width="80">
          <template #default="{ row }">
            <el-tag size="small" :type="URGENCY_TAG_TYPE[row.urgency] || 'info'" effect="plain">{{ row.urgency }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="92">
          <template #default="{ row }">
            <el-tag size="small" :type="STATUS_TAG_TYPE[row.status] || 'info'">{{ STATUS_LABELS[row.status] || row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="SLA" width="104">
          <template #default="{ row }">
            <el-tooltip :disabled="!row.slaStatus" :content="`响应截止 ${row.slaResponseDue || '-'} / 解决截止 ${row.slaResolveDue || '-'}`" placement="top">
              <el-tag v-if="row.slaStatus" size="small" :type="row.slaStatus.includes('超时') ? 'danger' : row.slaStatus === '即将超时' ? 'warning' : row.slaStatus === '已完成' ? 'success' : 'info'" effect="plain">
                {{ row.slaStatus }}{{ row.slaOverdueMinutes > 0 ? ` ${row.slaOverdueMinutes}m` : '' }}
              </el-tag>
              <span v-else class="muted">-</span>
            </el-tooltip>
          </template>
        </el-table-column>
        <el-table-column label="上报人" width="90">
          <template #default="{ row }">{{ row.reporterName || '-' }}</template>
        </el-table-column>
        <el-table-column label="负责人" width="90">
          <template #default="{ row }">{{ row.assigneeName || '未指派' }}</template>
        </el-table-column>
        <el-table-column prop="createdAt" label="上报时间" width="165" />
        <el-table-column label="操作" width="86" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click.stop="$router.push(`/work-orders/${row.id}`)">查看</el-button>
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

    <!-- 上报故障 -->
    <el-dialog v-model="createVisible" title="上报设备故障" width="620px">
      <el-form :model="form" :rules="rules" ref="formRef" label-width="92px">
        <el-form-item label="故障设备" prop="deviceId">
          <el-select v-model="form.deviceId" filterable placeholder="选择发生故障的设备" style="width: 100%">
            <el-option v-for="d in devices" :key="d.id" :label="`${d.name}（${d.deviceNo} · ${d.location}）`" :value="d.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="故障标题" prop="title">
          <el-input v-model="form.title" maxlength="60" show-word-limit placeholder="如：2号空压机排气温度高报警" />
        </el-form-item>
        <el-row :gutter="14">
          <el-col :span="12">
            <el-form-item label="故障类型" prop="faultType">
              <el-select v-model="form.faultType" style="width: 100%">
                <el-option v-for="t in FAULT_TYPES" :key="t" :label="t" :value="t" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="紧急程度" prop="urgency">
              <el-radio-group v-model="form.urgency">
                <el-radio-button value="高">高</el-radio-button>
                <el-radio-button value="中">中</el-radio-button>
                <el-radio-button value="低">低</el-radio-button>
              </el-radio-group>
            </el-form-item>
          </el-col>
        </el-row>
        <el-form-item prop="description">
          <template #label>
            <span class="desc-label">
              故障描述
              <el-button
                size="small"
                :type="recording ? 'danger' : 'primary'"
                plain
                :loading="transcribing"
                @click="toggleRecord"
              >{{ recording ? `■ 停止录音 ${recSeconds}s` : (transcribing ? '语音识别中…' : '🎤 语音输入') }}</el-button>
            </span>
          </template>
          <el-input v-model="form.description" type="textarea" :rows="4" maxlength="500" show-word-limit placeholder="描述故障现象、发生时间、报警信息等；也可点击「语音输入」口述后自动转文字" />
          <div v-if="recording" class="rec-hint">正在录音，请口述故障现象（最长 60 秒），再次点击按钮停止并自动转写为文字…</div>
          <div v-else-if="transcribing" class="rec-hint">正在调用本地 Whisper 模型转写语音，请稍候…</div>
        </el-form-item>
        <el-form-item label="现场照片">
          <input type="file" accept="image/*" @change="onFileChange" />
          <span v-if="uploading" class="muted" style="margin-left: 8px">上传中…</span>
          <img v-if="form.imageUrl" :src="form.imageUrl" class="preview" alt="现场照片" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitCreate">提交工单</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { useUserStore, STATUS_LABELS, STATUS_TAG_TYPE, URGENCY_TAG_TYPE } from '../stores/user'
import { getWorkOrders, createWorkOrder, getAllDevices, uploadFile, transcribeAudio } from '../api'

const route = useRoute()
const store = useUserStore()
const STATUS_OPTIONS = ['待派单', '待接单', '维修中', '待验收', '已归档', '已取消']
const FAULT_TYPES = ['机械故障', '电气故障', '液压故障', '润滑故障', '过热故障', '异响/振动', '泄漏', '控制系统故障', '其他']

const loading = ref(false)
const rows = ref([])
const total = ref(0)
const query = reactive({ keyword: '', status: '', urgency: '', scope: '', page: 1, size: 10 })

const createVisible = ref(false)
const formRef = ref()
const saving = ref(false)
const uploading = ref(false)
const devices = ref([])
const form = reactive({ deviceId: null, title: '', description: '', faultType: '机械故障', urgency: '中', imageUrl: '' })
const rules = {
  deviceId: [{ required: true, message: '请选择故障设备', trigger: 'change' }],
  title: [{ required: true, message: '请填写故障标题', trigger: 'blur' }],
  faultType: [{ required: true, message: '请选择故障类型', trigger: 'change' }],
  description: [{ required: true, message: '请填写故障描述', trigger: 'blur' }]
}

async function load() {
  loading.value = true
  try {
    const res = await getWorkOrders({
      keyword: query.keyword || undefined,
      status: query.status || undefined,
      urgency: query.urgency || undefined,
      scope: query.scope || undefined,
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

async function openCreate() {
  Object.assign(form, { deviceId: null, title: '', description: '', faultType: '机械故障', urgency: '中', imageUrl: '' })
  createVisible.value = true
  if (!devices.value.length) {
    try {
      // 停用 / 报废设备不允许报修（后端同样校验），下拉中直接排除
    devices.value = (await getAllDevices()).filter((d) => d.status === '正常' || d.status === '维修中')
    } catch (e) { /* ignore */ }
  }
}

async function onFileChange(e) {
  const file = e.target.files?.[0]
  if (!file) return
  uploading.value = true
  try {
    const res = await uploadFile(file)
    form.imageUrl = res.url
    ElMessage.success('图片已上传')
  } finally {
    uploading.value = false
    e.target.value = ''
  }
}

async function submitCreate() {
  await formRef.value.validate()
  saving.value = true
  try {
    const res = await createWorkOrder({ ...form })
    ElMessage.success(`工单已提交：${res.orderNo}`)
    createVisible.value = false
    query.page = 1
    load()
  } finally {
    saving.value = false
  }
}

// ---------------- 语音上报（浏览器 MediaRecorder 录音 → 后端 /api/ai/asr → faster-whisper 转写）----------------
const recording = ref(false)
const transcribing = ref(false)
const recSeconds = ref(0)
let mediaRecorder = null
let recStream = null
let recChunks = []
let recTimer = null

async function toggleRecord() {
  if (recording.value) {
    stopRecord()
    return
  }
  if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
    ElMessage.warning('当前浏览器不支持录音，请使用 Chrome / Edge，或手动输入故障描述')
    return
  }
  try {
    recStream = await navigator.mediaDevices.getUserMedia({ audio: true })
    const prefer = ['audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus', 'audio/mp4']
    const mime = prefer.find((m) => MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(m)) || ''
    mediaRecorder = mime ? new MediaRecorder(recStream, { mimeType: mime }) : new MediaRecorder(recStream)
    recChunks = []
    mediaRecorder.ondataavailable = (e) => { if (e.data && e.data.size > 0) recChunks.push(e.data) }
    mediaRecorder.onstop = async () => {
      if (recStream) { recStream.getTracks().forEach((t) => t.stop()); recStream = null }
      const type = mediaRecorder?.mimeType || 'audio/webm'
      const blob = new Blob(recChunks, { type })
      if (blob.size < 800) { ElMessage.warning('录音时间太短，请重新录制'); return }
      const ext = type.includes('mp4') ? 'm4a' : (type.includes('ogg') ? 'ogg' : 'webm')
      transcribing.value = true
      try {
        const res = await transcribeAudio(blob, `voice.${ext}`)
        const text = (res.text || '').trim()
        if (text) {
          form.description = form.description?.trim() ? `${form.description.trim()} ${text}` : text
          ElMessage.success(`语音识别完成（${res.audioSeconds || '-'} 秒，${res.durationMs || '-'} ms）`)
        } else {
          ElMessage.warning('没有识别到语音内容，请靠近麦克风重试')
        }
      } catch (e) { /* 拦截器已提示错误 */ } finally {
        transcribing.value = false
      }
    }
    mediaRecorder.start()
    recording.value = true
    recSeconds.value = 0
    recTimer = setInterval(() => {
      recSeconds.value++
      if (recSeconds.value >= 60) stopRecord()
    }, 1000)
  } catch (e) {
    ElMessage.error('无法访问麦克风：' + (e?.message || e))
    if (recStream) { recStream.getTracks().forEach((t) => t.stop()); recStream = null }
  }
}

function stopRecord() {
  if (recTimer) { clearInterval(recTimer); recTimer = null }
  recording.value = false
  try {
    if (mediaRecorder && mediaRecorder.state !== 'inactive') mediaRecorder.stop()
  } catch (e) { /* ignore */ }
}

onBeforeUnmount(() => {
  if (recTimer) clearInterval(recTimer)
  if (recStream) recStream.getTracks().forEach((t) => t.stop())
})

onMounted(async () => {
  if (route.query.status) query.status = String(route.query.status)
  if (route.query.scope && store.isEngineer) query.scope = String(route.query.scope)
  await load()
  if (route.query.create === '1') openCreate()
})
</script>

<style scoped>
.preview { display: block; margin-top: 8px; max-width: 220px; max-height: 150px; border-radius: 8px; border: 1px solid #eadfd0; object-fit: cover; }
.desc-label { display: inline-flex; align-items: center; gap: 8px; }
.rec-hint { font-size: 12px; color: #b0741f; margin-top: 4px; line-height: 1.5; }
</style>