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
  (error) => {
    ElMessage.error(error?.response?.data?.message || error.message || '网络异常，请检查后端服务')
    return Promise.reject(error)
  }
)

export default service