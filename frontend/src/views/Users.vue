<template>
  <div class="page">
    <div class="panel">
      <div class="toolbar">
        <el-input v-model="keyword" placeholder="搜索姓名 / 用户名 / 工号" clearable style="width: 240px" @keyup.enter="load" @clear="load" />
        <el-button type="primary" @click="load">查询</el-button>
        <div class="spacer"></div>
        <el-button type="primary" plain @click="openCreate">+ 新增用户</el-button>
      </div>

      <el-table :data="rows" v-loading="loading" stripe>
        <el-table-column prop="id" label="ID" width="64" />
        <el-table-column prop="username" label="用户名" width="120" />
        <el-table-column prop="realName" label="姓名" width="110" />
        <el-table-column prop="workerNo" label="工号" width="100" />
        <el-table-column prop="phone" label="手机号" width="130" />
        <el-table-column label="角色" min-width="180">
          <template #default="{ row }">
            <el-tag v-for="r in row.roles || []" :key="r" size="small" style="margin-right: 6px" :type="ROLE_TAG[r] || 'info'">{{ ROLE_LABELS[r] || r }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="86">
          <template #default="{ row }">
            <el-tag size="small" :type="row.status === 1 ? 'success' : 'info'">{{ row.status === 1 ? '启用' : '禁用' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="createdAt" label="创建时间" width="165" />
        <el-table-column label="操作" width="140" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
            <el-button link type="danger" :disabled="row.username === 'admin'" @click="remove(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <el-dialog v-model="formVisible" :title="form.id ? '编辑用户' : '新增用户'" width="560px">
      <el-form :model="form" :rules="rules" ref="formRef" label-width="86px">
        <el-row :gutter="14">
          <el-col :span="12">
            <el-form-item label="用户名" prop="username"><el-input v-model="form.username" :disabled="!!form.id" /></el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="姓名" prop="realName"><el-input v-model="form.realName" /></el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="密码" :prop="form.id ? '' : 'password'">
              <el-input v-model="form.password" type="password" show-password :placeholder="form.id ? '留空则不修改密码' : '初始密码'" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="工号"><el-input v-model="form.workerNo" /></el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="手机号"><el-input v-model="form.phone" /></el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="状态">
              <el-switch v-model="form.status" :active-value="1" :inactive-value="0" active-text="启用" inactive-text="禁用" />
            </el-form-item>
          </el-col>
          <el-col :span="24">
            <el-form-item label="角色" prop="roles">
              <el-checkbox-group v-model="form.roles">
                <el-checkbox v-for="r in roleOptions" :key="r.code" :value="r.code">{{ r.name }}</el-checkbox>
              </el-checkbox-group>
            </el-form-item>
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
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { ROLE_LABELS } from '../stores/user'
import { getUsers, getRoles, createUser, updateUser, deleteUser } from '../api'

const ROLE_TAG = { ADMIN: 'danger', DISPATCHER: 'warning', ENGINEER: 'primary', OPERATOR: 'success' }

const loading = ref(false)
const rows = ref([])
const keyword = ref('')
const roleOptions = ref([])

const formVisible = ref(false)
const formRef = ref()
const saving = ref(false)
const emptyForm = () => ({ id: null, username: '', password: '', realName: '', phone: '', workerNo: '', status: 1, roles: ['OPERATOR'] })
const form = reactive(emptyForm())
const rules = {
  username: [{ required: true, message: '请输入用户名', trigger: 'blur' }],
  password: [{ required: true, message: '请输入初始密码', trigger: 'blur' }],
  realName: [{ required: true, message: '请输入姓名', trigger: 'blur' }],
  roles: [{ type: 'array', required: true, message: '至少选择一个角色', trigger: 'change' }]
}

async function load() {
  loading.value = true
  try {
    rows.value = await getUsers({ keyword: keyword.value || undefined })
  } finally { loading.value = false }
}

function openCreate() {
  Object.assign(form, emptyForm())
  formVisible.value = true
}

function openEdit(row) {
  Object.assign(form, emptyForm(), row, { password: '', roles: [...(row.roles || [])] })
  formVisible.value = true
}

async function save() {
  await formRef.value.validate()
  saving.value = true
  try {
    if (form.id) {
      await updateUser(form.id, { ...form })
      ElMessage.success('用户已更新')
    } else {
      await createUser({ ...form })
      ElMessage.success('用户已新增')
    }
    formVisible.value = false
    load()
  } finally { saving.value = false }
}

async function remove(row) {
  await ElMessageBox.confirm(`确认删除用户「${row.realName}（${row.username}）」？`, '删除确认', { type: 'warning' })
  await deleteUser(row.id)
  ElMessage.success('已删除')
  load()
}

onMounted(async () => {
  try { roleOptions.value = await getRoles() } catch (e) { /* ignore */ }
  load()
})
</script>