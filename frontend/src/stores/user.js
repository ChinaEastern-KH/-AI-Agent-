import { defineStore } from 'pinia'
import { login as apiLogin, getMe } from '../api'

export const ROLE_LABELS = {
  ADMIN: '系统管理员',
  DISPATCHER: '调度员',
  ENGINEER: '维修工程师',
  OPERATOR: '一线操作工'
}

export const STATUS_LABELS = {
  WAITING_ASSIGN: '待派单',
  WAITING_ACCEPT: '待接单',
  REPAIRING: '维修中',
  WAITING_ARCHIVE: '待验收',
  ARCHIVED: '已归档',
  CANCELLED: '已取消'
}

export const STATUS_TAG_TYPE = {
  待派单: 'danger',
  待接单: 'warning',
  维修中: 'primary',
  待验收: 'info',
  已归档: 'success',
  已取消: 'info'
}

export const URGENCY_TAG_TYPE = {
  高: 'danger',
  中: 'warning',
  低: 'info'
}

export const ACTION_LABELS = {
  CREATE: '上报故障',
  ASSIGN: '派单',
  ACCEPT: '接单',
  COMPLETE: '维修完成',
  ARCHIVE: '归档',
  CANCEL: '取消',
  RATE: '满意度评价',
  COLLAB: '跨部门协作'
}

export const useUserStore = defineStore('user', {
  state: () => ({
    token: localStorage.getItem('aiops_token') || '',
    user: JSON.parse(localStorage.getItem('aiops_user') || 'null')
  }),
  getters: {
    roles: (state) => state.user?.roles || [],
    isAdmin: (state) => (state.user?.roles || []).includes('ADMIN'),
    isDispatcher: (state) => (state.user?.roles || []).includes('DISPATCHER'),
    isEngineer: (state) => (state.user?.roles || []).includes('ENGINEER')
  },
  actions: {
    async login(form) {
      const data = await apiLogin(form)
      this.token = data.token
      this.user = data.user
      localStorage.setItem('aiops_token', data.token)
      localStorage.setItem('aiops_user', JSON.stringify(data.user))
      return data
    },
    async fetchMe() {
      const me = await getMe()
      this.user = me
      localStorage.setItem('aiops_user', JSON.stringify(me))
      return me
    },
    logout() {
      this.token = ''
      this.user = null
      localStorage.removeItem('aiops_token')
      localStorage.removeItem('aiops_user')
    },
    hasRole(...roles) {
      const own = this.user?.roles || []
      return roles.some((r) => own.includes(r))
    }
  }
})