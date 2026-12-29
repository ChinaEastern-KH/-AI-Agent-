<template>
  <div class="page">
    <div class="panel">
      <div class="toolbar">
        <div>
          <h3 class="panel-title" style="margin: 0">租户管理（多租户数据隔离）</h3>
          <div class="muted" style="margin-top: 4px; font-size: 12px">
            每个租户拥有独立的用户、设备、工单、备件、知识库、预警与 AI 会话数据；登录时填写租户编码（默认 default）
          </div>
        </div>
        <div class="spacer"></div>
        <el-button @click="load">刷新</el-button>
        <el-button type="primary" @click="openCreate">+ 新建租户</el-button>
      </div>

      <el-table :data="rows" v-loading="loading" stripe>
        <el-table-column prop="id" label="ID" width="66" />
        <el-table-column prop="code" label="租户编码" width="120">
          <template #default="{ row }"><span class="mono">{{ row.code }}</span></template>
        </el-table-column>
        <el-table-column prop="name" label="租户名称" min-width="150" />
        <el-table-column label="状态" width="88">
          <template #default="{ row }">
            <el-tag size="small" :type="row.status === 1 ? 'success' : 'info'">{{ row.status === 1 ? '启用' : '停用' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="userCount" label="用户" width="70" />
        <el-table-column prop="deviceCount" label="设备" width="70" />
        <el-table-column prop="orderCount" label="工单" width="70" />
        <el-table-column prop="docCount" label="知识文档" width="86" />
        <el-table-column prop="createdAt" label="创建时间" width="165" />
        <el-table-column label="操作" width="110" fixed="right">
          <template #default="{ row }">
            <el-button v-if="row.status === 1 && row.id !== 1" link type="danger" @click="toggle(row, 0)">停用</el-button>
            <el-button v-if="row.status !== 1" link type="success" @click="toggle(row, 1)">启用</el-button>
            <span v-if="row.id === 1" class="muted">默认租户</span>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <el-dialog v-model="createVisible" title="新建租户" width="520px">
      <el-form :model="form" :rules="rules" ref="formRef" label-width="110px">
        <el-form-item label="租户编码" prop="code">
          <el-input v-model="form.code" placeholder="小写字母/数字/短横线，如 factory2" maxlength="30" />
        </el-form-item>
        <el-form-item label="租户名称" prop="name">
          <el-input v-model="form.name" placeholder="如：第二分厂" maxlength="40" />
        </el-form-item>
        <el-form-item label="管理员账号" prop="adminUsername">
          <el-input v-model="form.adminUsername" placeholder="如 admin2（该租户内唯一）" maxlength="30" />
        </el-form-item>
        <el-form-item label="管理员姓名" prop="adminRealName">
          <el-input v-model="form.adminRealName" placeholder="如：第二分厂管理员" maxlength="30" />
        </el-form-item>
        <el-form-item label="初始密码" prop="adminPassword">
          <el-input v-model="form.adminPassword" placeholder="默认 123456" maxlength="30" />
        </el-form-item>
        <el-alert type="info" :closable="false" show-icon
          title="创建后自动初始化：9 个设备类别 + 17 条预警规则 + 1 个 ADMIN 管理员账号；业务数据（设备/工单/知识库等）为空，与其它租户完全隔离。" />
      </el-form>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submit">创建租户</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { getTenants, createTenant, updateTenantStatus } from '../api'

const loading = ref(false)
const rows = ref([])
const createVisible = ref(false)
const saving = ref(false)
const formRef = ref()
const form = reactive({ code: '', name: '', adminUsername: '', adminRealName: '', adminPassword: '123456' })
const rules = {
  code: [{ required: true, pattern: /^[a-z0-9][a-z0-9_-]{1,29}$/, message: '小写字母/数字/短横线开头，长度 2~30', trigger: 'blur' }],
  name: [{ required: true, message: '请填写租户名称', trigger: 'blur' }],
  adminUsername: [{ required: true, message: '请填写管理员账号', trigger: 'blur' }],
  adminPassword: [{ required: true, message: '请填写初始密码', trigger: 'blur' }]
}

async function load() {
  loading.value = true
  try {
    rows.value = await getTenants()
  } finally {
    loading.value = false
  }
}

function openCreate() {
  Object.assign(form, { code: '', name: '', adminUsername: '', adminRealName: '', adminPassword: '123456' })
  createVisible.value = true
}

async function submit() {
  await formRef.value.validate()
  saving.value = true
  try {
    const res = await createTenant({ ...form })
    ElMessage.success(`租户「${res.name}」已创建，管理员 ${res.adminUsername}（登录时租户编码填 ${res.code}）`)
    createVisible.value = false
    load()
  } finally {
    saving.value = false
  }
}

async function toggle(row, status) {
  await ElMessageBox.confirm(`确认${status === 1 ? '启用' : '停用'}租户「${row.name}」？停用后该租户所有账号将无法登录。`, '提示', { type: 'warning' })
  await updateTenantStatus(row.id, status)
  ElMessage.success('已更新')
  load()
}

onMounted(load)
</script>

<style scoped>
.mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
</style>