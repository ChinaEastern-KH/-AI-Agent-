<template>
  <el-container class="layout">
    <el-aside width="228px" class="aside">
      <div class="brand">
        <div class="brand-mark">AI</div>
        <div>
          <div class="brand-title">智能设备运维</div>
          <div class="brand-sub">AI Agent 运维管理系统</div>
        </div>
      </div>
      <el-menu
        :default-active="activeMenu"
        router
        class="menu"
        background-color="transparent"
        text-color="#e8d9c8"
        active-text-color="#ffffff"
      >
        <el-menu-item v-for="item in menus" :key="item.path" :index="item.path">
          <el-icon><component :is="item.icon" /></el-icon>
          <span>{{ item.title }}</span>
        </el-menu-item>
      </el-menu>
      <div class="aside-foot">中国石油大学（北京）<br />软件工程毕业设计</div>
    </el-aside>
    <el-container>
      <el-header class="header">
        <div class="header-title">{{ route.meta.title || '工作台' }}</div>
        <div class="header-right">
          <span class="tenant-pill" v-if="store.user?.tenantName">租户：{{ store.user.tenantName }}</span>
          <span class="ai-pill" :class="{ off: !aiOnline }">
            <i class="dot"></i>{{ aiOnline ? 'AI 服务在线' : 'AI 服务离线（工单正常）' }}
          </span>
          <el-dropdown @command="onCommand">
            <span class="user-chip">
              <span class="avatar">{{ (store.user?.realName || 'U').slice(0, 1) }}</span>
              {{ store.user?.realName }}
              <el-icon><ArrowDown /></el-icon>
            </span>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item disabled>{{ roleText }}</el-dropdown-item>
                <el-dropdown-item divided command="logout">退出登录</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </el-header>
      <el-main class="main">
        <router-view />
      </el-main>
    </el-container>
  </el-container>
</template>

<script setup>
import { computed, onMounted, onBeforeUnmount, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useUserStore, ROLE_LABELS } from '../stores/user'
import { getAiStatus } from '../api'

const route = useRoute()
const router = useRouter()
const store = useUserStore()
const aiOnline = ref(false)
let timer = null

const allMenus = [
  { path: '/workbench', title: '我的工作台', icon: 'HomeFilled' },
  { path: '/dashboard', title: '运营分析', icon: 'Odometer', roles: ['ADMIN', 'DISPATCHER'] },
  { path: '/command', title: '应急指挥大屏', icon: 'DataBoard', roles: ['ADMIN', 'DISPATCHER'] },
  { path: '/devices', title: '设备台账', icon: 'Monitor' },
  { path: '/work-orders', title: '工单管理', icon: 'Tickets' },
  { path: '/alerts', title: '预警中心', icon: 'Bell', roles: ['ADMIN', 'DISPATCHER', 'ENGINEER'] },
  { path: '/stats', title: '绩效统计', icon: 'DataAnalysis', roles: ['ADMIN', 'DISPATCHER'] },
  { path: '/ai', title: 'AI 智能诊断', icon: 'ChatDotRound' },
  { path: '/knowledge', title: '知识库管理', icon: 'Collection', roles: ['ADMIN', 'DISPATCHER', 'ENGINEER'] },
  { path: '/spare-parts', title: '备件管理', icon: 'Box', roles: ['ADMIN', 'DISPATCHER', 'ENGINEER'] },
  { path: '/users', title: '用户管理', icon: 'User', roles: ['ADMIN'] },
  { path: '/tenants', title: '租户管理', icon: 'OfficeBuilding', roles: ['ADMIN'], platformOnly: true }
]

const menus = computed(() => allMenus.filter((m) => (!m.roles || store.hasRole(...m.roles))
  && (!m.platformOnly || store.user?.tenantCode === 'default')))

const activeMenu = computed(() => {
  if (route.path.startsWith('/work-orders')) return '/work-orders'
  return route.path
})

const roleText = computed(() => (store.roles || []).map((r) => ROLE_LABELS[r] || r).join(' / '))

async function refreshAiStatus() {
  try {
    const status = await getAiStatus()
    aiOnline.value = !!status.healthy
  } catch (e) {
    aiOnline.value = false
  }
}

function onCommand(cmd) {
  if (cmd === 'logout') {
    store.logout()
    router.push('/login')
  }
}

onMounted(() => {
  refreshAiStatus()
  timer = setInterval(refreshAiStatus, 30000)
})
onBeforeUnmount(() => {
  if (timer) clearInterval(timer)
})
</script>

<style scoped>
.layout { height: 100vh; }
.aside {
  background: linear-gradient(180deg, #5b141b 0%, #3a0f15 55%, #240b0f 100%);
  display: flex;
  flex-direction: column;
  padding: 18px 12px 14px;
}
.brand { display: flex; align-items: center; gap: 10px; padding: 6px 8px 18px; border-bottom: 1px solid rgba(255, 255, 255, 0.12); }
.brand-mark {
  width: 42px; height: 42px; border-radius: 10px;
  background: linear-gradient(135deg, #d6a655, #a9792f);
  color: #3a0f15; font-weight: 800; font-size: 17px;
  display: flex; align-items: center; justify-content: center;
}
.brand-title { color: #fff; font-size: 15px; font-weight: 700; letter-spacing: 1px; }
.brand-sub { color: #cdb8a8; font-size: 11px; margin-top: 3px; }
.menu { border-right: none; margin-top: 12px; flex: 1; }
.menu :deep(.el-menu-item) { height: 46px; border-radius: 8px; margin: 3px 0; }
.menu :deep(.el-menu-item:hover) { background: rgba(255, 255, 255, 0.08); }
.menu :deep(.el-menu-item.is-active) { background: linear-gradient(90deg, rgba(169, 121, 47, 0.55), rgba(169, 121, 47, 0.12)); font-weight: 600; }
.aside-foot { color: #9c7f6c; font-size: 11px; text-align: center; line-height: 1.6; padding-top: 10px; border-top: 1px solid rgba(255, 255, 255, 0.1); }
.header {
  height: 60px; background: #fff; display: flex; align-items: center; justify-content: space-between;
  padding: 0 24px; border-bottom: 1px solid #eadfd0; box-shadow: 0 1px 6px rgba(60, 40, 20, 0.04);
}
.header-title { font-size: 16px; font-weight: 700; color: #26221e; }
.header-right { display: flex; align-items: center; gap: 16px; }
.ai-pill { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: #3c7a4a; background: #edf5ee; padding: 4px 10px; border-radius: 999px; }
.ai-pill .dot { width: 7px; height: 7px; border-radius: 50%; background: #4f9d63; display: inline-block; }
.ai-pill.off { color: #a33a2f; background: #fbeeea; }
.ai-pill.off .dot { background: #c4553f; }
.tenant-pill { font-size: 12px; color: #6b4b1e; background: #f7eedd; border: 1px solid #ead7b6; padding: 4px 10px; border-radius: 999px; }
.user-chip { display: inline-flex; align-items: center; gap: 8px; cursor: pointer; color: #3b312a; font-size: 14px; }
.avatar { width: 30px; height: 30px; border-radius: 50%; background: #8c1d25; color: #fff; display: inline-flex; align-items: center; justify-content: center; font-size: 13px; font-weight: 600; }
.main { background: #f6f1e8; padding: 20px 22px; overflow-y: auto; }
</style>