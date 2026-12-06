import axios, { type AxiosRequestConfig } from 'axios'
import { ElMessage } from 'element-plus'
import { ADMIN_NAME_KEY, ADMIN_TOKEN_KEY } from '@/stores/auth'

const request = axios.create({
  // 支持部署到不同后端域名（S10）：未配置时仍走同源 /api
  baseURL: import.meta.env.VITE_API_BASE_URL || '/api',
  timeout: 30000,
})

/** 后端 detail 可能是字符串 / {code,message} / Pydantic 数组 → 统一成一句人话 */
function extractMessage(detail: unknown, fallback: string): string {
  if (typeof detail === 'string') return detail.trim() || fallback
  if (Array.isArray(detail)) {
    const first = detail[0] as { msg?: string } | undefined
    return first?.msg || fallback
  }
  if (detail && typeof detail === 'object') {
    const obj = detail as { message?: string }
    if (obj.message) return obj.message
  }
  return fallback
}

request.interceptors.request.use(
  (config) => {
    const token = localStorage.getItem(ADMIN_TOKEN_KEY)
    if (token) {
      config.headers.Authorization = `Bearer ${token}`
    }
    return config
  },
  (error) => Promise.reject(error),
)

request.interceptors.response.use(
  (response) => response.data,
  (error) => {
    const message = extractMessage(
      error.response?.data?.detail,
      error.message || '请求失败',
    )
    ElMessage.error(message)

    // 登录接口自身的 401/403 只提示、不跳转（否则整页刷新会把提示冲掉）
    const isLoginRequest = String(error.config?.url ?? '').includes('/admin/auth/login')
    if (error.response?.status === 401 && !isLoginRequest) {
      localStorage.removeItem(ADMIN_TOKEN_KEY)
      localStorage.removeItem(ADMIN_NAME_KEY)
      window.location.href = `${import.meta.env.BASE_URL}login`
    }

    return Promise.reject(error)
  },
)

// Wrapper with proper typing
export function get<T = unknown>(url: string, config?: AxiosRequestConfig): Promise<T> {
  return request.get(url, config) as Promise<T>
}

export function post<T = unknown>(url: string, data?: unknown, config?: AxiosRequestConfig): Promise<T> {
  return request.post(url, data, config) as Promise<T>
}

export function put<T = unknown>(url: string, data?: unknown, config?: AxiosRequestConfig): Promise<T> {
  return request.put(url, data, config) as Promise<T>
}

export function patch<T = unknown>(url: string, data?: unknown, config?: AxiosRequestConfig): Promise<T> {
  return request.patch(url, data, config) as Promise<T>
}

export function del<T = unknown>(url: string, config?: AxiosRequestConfig): Promise<T> {
  return request.delete(url, config) as Promise<T>
}

// Alias for del
export { del as remove }

export default request
