import { createRouter, createWebHistory } from 'vue-router'
import { ElMessage } from 'element-plus'

const routes = [
  {
    path: '/login',
    name: 'Login',
    component: () => import('../views/Login.vue'),
    meta: { public: true, title: '登录' }
  },
  {
    path: '/',
    component: () => import('../layout/MainLayout.vue'),
    redirect: '/workbench',
    children: [
      { path: 'workbench', name: 'Workbench', component: () => import('../views/Workbench.vue'), meta: { title: '我的工作台' } },
      { path: 'dashboard', name: 'Dashboard', component: () => import('../views/Dashboard.vue'), meta: { title: '运营分析', roles: ['ADMIN', 'DISPATCHER'] } },
      { path: 'devices', name: 'Devices', component: () => import('../views/Devices.vue'), meta: { title: '设备台账' } },
      { path: 'work-orders', name: 'WorkOrders', component: () => import('../views/WorkOrders.vue'), meta: { title: '工单管理' } },
      { path: 'work-orders/:id', name: 'WorkOrderDetail', component: () => import('../views/WorkOrderDetail.vue'), meta: { title: '工单详情' } },
      { path: 'alerts', name: 'Alerts', component: () => import('../views/Alerts.vue'), meta: { title: '预警中心', roles: ['ADMIN', 'DISPATCHER', 'ENGINEER'] } },
      { path: 'sla', name: 'SlaCenter', component: () => import('../views/SlaCenter.vue'), meta: { title: 'SLA 与值班', roles: ['ADMIN', 'DISPATCHER'] } },
      { path: 'notifications', name: 'Notifications', component: () => import('../views/Notifications.vue'), meta: { title: '通知中心' } },
      { path: 'stats', name: 'Stats', component: () => import('../views/Stats.vue'), meta: { title: '绩效统计', roles: ['ADMIN', 'DISPATCHER'] } },
      { path: 'ai', name: 'AiDiagnosis', component: () => import('../views/AiDiagnosis.vue'), meta: { title: 'AI 智能诊断' } },
      { path: 'knowledge', name: 'Knowledge', component: () => import('../views/Knowledge.vue'), meta: { title: '知识库管理', roles: ['ADMIN', 'DISPATCHER', 'ENGINEER'] } },
      { path: 'experience', name: 'Experience', component: () => import('../views/Experience.vue'), meta: { title: '经验案例库', roles: ['ADMIN', 'DISPATCHER', 'ENGINEER'] } },
      { path: 'learning', name: 'Learning', component: () => import('../views/Learning.vue'), meta: { title: '学习闭环', roles: ['ADMIN', 'DISPATCHER', 'ENGINEER'] } },
      { path: 'spare-parts', name: 'SpareParts', component: () => import('../views/SpareParts.vue'), meta: { title: '备件管理', roles: ['ADMIN', 'DISPATCHER', 'ENGINEER'] } },
      { path: 'users', name: 'Users', component: () => import('../views/Users.vue'), meta: { title: '用户管理', roles: ['ADMIN'] } },
      { path: 'tenants', name: 'Tenants', component: () => import('../views/Tenants.vue'), meta: { title: '租户管理', roles: ['ADMIN'], platformOnly: true } }
    ]
  },
  {
    // 可视化应急指挥大屏：独立全屏深色页面（不在 MainLayout 内）
    path: '/command',
    name: 'CommandCenter',
    component: () => import('../views/CommandCenter.vue'),
    meta: { title: '应急指挥大屏', roles: ['ADMIN', 'DISPATCHER'] }
  },
  { path: '/:pathMatch(.*)*', redirect: '/workbench' }
]

const router = createRouter({
  history: createWebHistory(),
  routes
})

router.beforeEach((to) => {
  const token = localStorage.getItem('aiops_token')
  if (to.meta.public) {
    return true
  }
  if (!token) {
    return { path: '/login' }
  }
  const user = JSON.parse(localStorage.getItem('aiops_user') || 'null')
  if (to.meta.roles && to.meta.roles.length) {
    const own = user?.roles || []
    if (!to.meta.roles.some((r) => own.includes(r))) {
      ElMessage.warning('当前角色无权访问该页面')
      return { path: '/workbench' }
    }
  }
  if (to.meta.platformOnly && user?.tenantCode !== 'default') {
    ElMessage.warning('仅平台租户管理员可访问该页面')
    return { path: '/workbench' }
  }
  return true
})

router.afterEach((to) => {
  document.title = `${to.meta.title || '工作台'} · 智能设备运维管理系统`
})

export default router