<template>
  <div class="login-page">
    <div class="login-card">
      <div class="left">
        <div class="badge">中国石油大学（北京）· 软件工程毕业设计</div>
        <h1>基于 AI Agent 的<br />智能设备运维管理系统</h1>
        <p class="desc">业务流程 + 智能推理一体化：设备台账、工单闭环、知识库与多 Agent 故障诊断。</p>
        <ul class="points">
          <li>知识图谱增强 RAG，维修建议可溯源</li>
          <li>查询重写 / 混合检索 / 反思生成 多 Agent 协同</li>
          <li>业务与 AI 服务解耦，AI 异常自动降级</li>
        </ul>
      </div>
      <div class="right">
        <h2>欢迎登录</h2>
        <p class="hint">演示账号密码均为 123456，可点击下方快速填充</p>
        <el-form :model="form" :rules="rules" ref="formRef" size="large" @submit.prevent>
          <el-form-item prop="tenantCode">
            <el-input v-model="form.tenantCode" placeholder="租户编码（默认 default）" prefix-icon="OfficeBuilding" />
          </el-form-item>
          <el-form-item prop="username">
            <el-input v-model="form.username" placeholder="用户名" prefix-icon="User" />
          </el-form-item>
          <el-form-item prop="password">
            <el-input v-model="form.password" type="password" placeholder="密码" show-password prefix-icon="Lock" @keyup.enter="submit" />
          </el-form-item>
          <el-button type="primary" class="submit-btn" :loading="loading" @click="submit">登 录</el-button>
        </el-form>
        <div class="demo">
          <span>快速填充：</span>
          <el-tag v-for="acc in accounts" :key="acc.username" class="demo-tag" @click="fill(acc)">{{ acc.label }}</el-tag>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { useUserStore } from '../stores/user'

const router = useRouter()
const store = useUserStore()
const formRef = ref()
const loading = ref(false)
const form = reactive({ tenantCode: 'default', username: 'admin', password: '123456' })
const rules = {
  tenantCode: [{ required: true, message: '请输入租户编码（默认 default）', trigger: 'blur' }],
  username: [{ required: true, message: '请输入用户名', trigger: 'blur' }],
  password: [{ required: true, message: '请输入密码', trigger: 'blur' }]
}
const accounts = [
  { username: 'admin', password: '123456', label: '系统管理员' },
  { username: 'dispatcher', password: '123456', label: '调度员' },
  { username: 'engineer', password: '123456', label: '维修工程师' },
  { username: 'operator', password: '123456', label: '一线操作工' }
]

function fill(acc) {
  form.username = acc.username
  form.password = acc.password
}

async function submit() {
  await formRef.value.validate()
  loading.value = true
  try {
    await store.login({ ...form })
    ElMessage.success('登录成功')
    router.push('/dashboard')
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.login-page {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  background:
    radial-gradient(circle at 15% 20%, rgba(169, 121, 47, 0.35), transparent 40%),
    radial-gradient(circle at 85% 80%, rgba(140, 29, 37, 0.45), transparent 45%),
    linear-gradient(135deg, #3a0f15 0%, #5b141b 55%, #2b0c11 100%);
  padding: 24px;
}
.login-card {
  width: 920px;
  max-width: 100%;
  display: flex;
  border-radius: 18px;
  overflow: hidden;
  box-shadow: 0 24px 60px rgba(0, 0, 0, 0.4);
  background: #fff;
}
.left {
  flex: 1.15;
  background: linear-gradient(160deg, #7c1a22 0%, #5b141b 60%, #3f0f15 100%);
  color: #fff;
  padding: 46px 40px;
  display: flex;
  flex-direction: column;
  justify-content: center;
}
.badge {
  display: inline-block;
  font-size: 12px;
  color: #f0d7a8;
  border: 1px solid rgba(240, 215, 168, 0.5);
  padding: 4px 10px;
  border-radius: 999px;
  width: fit-content;
  margin-bottom: 22px;
}
.left h1 { font-size: 27px; line-height: 1.45; margin: 0 0 16px; letter-spacing: 1px; }
.desc { font-size: 13.5px; color: #e9d6c8; line-height: 1.7; margin: 0 0 22px; }
.points { margin: 0; padding-left: 18px; color: #f3e6d8; font-size: 13px; line-height: 2.1; }
.right { flex: 1; padding: 48px 42px; display: flex; flex-direction: column; justify-content: center; }
.right h2 { margin: 0 0 6px; font-size: 23px; color: #26221e; }
.hint { margin: 0 0 22px; color: #8a7c6e; font-size: 12.5px; }
.submit-btn { width: 100%; height: 44px; font-size: 15px; letter-spacing: 4px; margin-top: 4px; }
.demo { margin-top: 20px; font-size: 12.5px; color: #8a7c6e; display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.demo-tag { cursor: pointer; }
</style>