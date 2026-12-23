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
    <el-drawer v-model="drawerVisible" :title="drawerTitle" size="540px">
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
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useUserStore } from '../stores/user'
import { getDevices, getDevice, getCategories, createDevice, updateDevice, deleteDevice, getDeviceQrcode } from '../api'

const store = useUserStore()
const STATUS_OPTIONS = ['正常', '维修中', '停用', '报废']
const STATUS_TAG = { 正常: 'success', 维修中: 'warning', 停用: 'info', 报废: 'danger' }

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
  drawerVisible.value = true
  const res = await getDevice(row.id)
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
</style>