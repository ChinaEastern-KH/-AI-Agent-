<template>
  <div class="page">
    <div class="panel">
      <div class="toolbar">
        <el-input v-model="keyword" placeholder="搜索备件名称 / 编号 / 型号" clearable style="width: 240px" @keyup.enter="load" @clear="load" />
        <el-checkbox v-model="lowOnly" @change="load">仅看低库存</el-checkbox>
        <el-button type="primary" @click="load">查询</el-button>
        <div class="spacer"></div>
        <el-button v-if="store.isAdmin" type="primary" plain @click="openCreate">+ 新增备件</el-button>
      </div>

      <el-table :data="rows" v-loading="loading" stripe>
        <el-table-column prop="partNo" label="备件编号" width="110" />
        <el-table-column prop="name" label="备件名称" min-width="170" />
        <el-table-column prop="model" label="适用型号" width="130" />
        <el-table-column label="库存" width="110">
          <template #default="{ row }">
            <span :style="{ color: row.stock <= row.safetyStock ? '#c0392b' : '#2f6b46', fontWeight: 700 }">{{ row.stock }} {{ row.unit }}</span>
            <el-tag v-if="row.stock <= row.safetyStock" size="small" type="danger" style="margin-left: 6px">低库存</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="safetyStock" label="安全库存" width="90" />
        <el-table-column prop="unit" label="单位" width="70" />
        <el-table-column prop="location" label="库位" width="100" />
        <el-table-column prop="updatedAt" label="更新时间" width="165" />
        <el-table-column v-if="store.isAdmin" label="操作" width="140" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
            <el-button link type="danger" @click="remove(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <el-dialog v-model="formVisible" :title="form.id ? '编辑备件' : '新增备件'" width="560px">
      <el-form :model="form" :rules="rules" ref="formRef" label-width="92px">
        <el-row :gutter="14">
          <el-col :span="12"><el-form-item label="备件编号" prop="partNo"><el-input v-model="form.partNo" /></el-form-item></el-col>
          <el-col :span="12"><el-form-item label="备件名称" prop="name"><el-input v-model="form.name" /></el-form-item></el-col>
          <el-col :span="12"><el-form-item label="适用型号"><el-input v-model="form.model" /></el-form-item></el-col>
          <el-col :span="12"><el-form-item label="库位"><el-input v-model="form.location" /></el-form-item></el-col>
          <el-col :span="12"><el-form-item label="当前库存" prop="stock"><el-input-number v-model="form.stock" :min="0" style="width: 100%" /></el-form-item></el-col>
          <el-col :span="12"><el-form-item label="安全库存" prop="safetyStock"><el-input-number v-model="form.safetyStock" :min="0" style="width: 100%" /></el-form-item></el-col>
          <el-col :span="12"><el-form-item label="单位"><el-input v-model="form.unit" /></el-form-item></el-col>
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
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useUserStore } from '../stores/user'
import { getSpareParts, createSparePart, updateSparePart, deleteSparePart } from '../api'

const store = useUserStore()
const loading = ref(false)
const rows = ref([])
const keyword = ref('')
const lowOnly = ref(false)

const formVisible = ref(false)
const formRef = ref()
const saving = ref(false)
const emptyForm = () => ({ id: null, partNo: '', name: '', model: '', stock: 0, safetyStock: 2, unit: '件', location: '' })
const form = reactive(emptyForm())
const rules = {
  partNo: [{ required: true, message: '请输入备件编号', trigger: 'blur' }],
  name: [{ required: true, message: '请输入备件名称', trigger: 'blur' }],
  stock: [{ required: true, message: '请输入库存', trigger: 'blur' }],
  safetyStock: [{ required: true, message: '请输入安全库存', trigger: 'blur' }]
}

async function load() {
  loading.value = true
  try {
    rows.value = await getSpareParts({ keyword: keyword.value || undefined, lowStock: lowOnly.value ? true : undefined })
  } finally { loading.value = false }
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
    if (form.id) {
      await updateSparePart(form.id, { ...form })
      ElMessage.success('备件已更新')
    } else {
      await createSparePart({ ...form })
      ElMessage.success('备件已新增')
    }
    formVisible.value = false
    load()
  } finally { saving.value = false }
}

async function remove(row) {
  await ElMessageBox.confirm(`确认删除备件「${row.name}」？`, '删除确认', { type: 'warning' })
  await deleteSparePart(row.id)
  ElMessage.success('已删除')
  load()
}

onMounted(load)
</script>