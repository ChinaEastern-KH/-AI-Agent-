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
        <el-table-column prop="title" label="标题" min-width="180" show-overflow-tooltip />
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
        <el-form-item label="故障描述" prop="description">
          <el-input v-model="form.description" type="textarea" :rows="4" maxlength="500" show-word-limit placeholder="描述故障现象、发生时间、报警信息等" />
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
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { useUserStore, STATUS_LABELS, STATUS_TAG_TYPE, URGENCY_TAG_TYPE } from '../stores/user'
import { getWorkOrders, createWorkOrder, getAllDevices, uploadFile } from '../api'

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

onMounted(load)
</script>

<style scoped>
.preview { display: block; margin-top: 8px; max-width: 220px; max-height: 150px; border-radius: 8px; border: 1px solid #eadfd0; object-fit: cover; }
</style>