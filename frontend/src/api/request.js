import axios from 'axios'
import { ElMessage } from 'element-plus'
import router from '../router'

const service = axios.create({
  baseURL: '/api',
  timeout: 90000
})

service.interceptors.request.use((config) => {
  const token = localStorage.getItem('aiops_token')
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

service.interceptors.response.use(
  (response) => {
    const res = response.data
    if (response.config.responseType === 'blob') {
      return res
    }
    if (res && typeof res === 'object' && 'code' in res) {
      if (res.code === 200) {
        return res.data
      }
      if (res.code === 401) {
        localStorage.removeItem('aiops_token')
        localStorage.removeItem('aiops_user')
        if (router.currentRoute.value.path !== '/login') {
          router.push('/login')
        }
        ElMessage.error(res.message || '登录已过期，请重新登录')
        return Promise.reject(new Error(res.message || 'unauthorized'))
      }
      ElMessage.error(res.message || '操作失败')
      return Promise.reject(new Error(res.message || 'error'))
    }
    return res
  },
  async (error) => {
    const config = error.config || {}
    const isNetwork = !error.response
    const status = error.response?.status
    const method = (config.method || 'get').toLowerCase()
    // 弱网适配：仅对幂等 GET 在断网/网关超时场景下自动重试一次，避免重复提交工单
    if ((isNetwork || [502, 503, 504].includes(status)) && method === 'get' && !config._retried) {
      config._retried = true
      await new Promise((resolve) => setTimeout(resolve, 600))
      return service(config)
    }
    const msg = error?.response?.data?.message || (
      isNetwork ? '网络不可用或服务响应超时，请检查局域网连接后重试' : (error.message || '网络异常，请检查后端服务')
    )
    ElMessage.error(msg)
    error.userMessage = msg
    return Promise.reject(error)
  }
)

export default service