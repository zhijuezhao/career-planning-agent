import axios, { type AxiosRequestConfig, type InternalAxiosRequestConfig } from 'axios'
import { ElMessage } from 'element-plus'
import { ADMIN_NAME_KEY, ADMIN_TOKEN_KEY } from '@/stores/auth'

const request = axios.create({
  // 支持部署到不同后端域名（S10）：未配置时仍走同源 /api
  baseURL: import.meta.env.VITE_API_BASE_URL || '/api',
  // 默认 30 秒：查询类接口足够，也能让"后端没起来"快速暴露。
  timeout: 30000,
})

/**
 * 慢接口的独立超时（3 分钟）。
 *
 * 真实情况：点「通过」会把样本喂给统一导入管线（LLM 抽取 + 向量化 + 角色聚合），
 * 一批 20 多条实测要跑 40~90 秒。用 30 秒会把"还在跑"误报成"连不上后端"，
 * 用户一重试就重复入库——所以这类写操作单独给长超时。
 */
export const LONG_TIMEOUT = 180000

const longRequest = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL || '/api',
  timeout: LONG_TIMEOUT,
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

function attachAuth(config: InternalAxiosRequestConfig) {
  const token = localStorage.getItem(ADMIN_TOKEN_KEY)
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
}

function handleFailure(error: { response?: { status?: number; data?: { detail?: unknown } }; message?: string; config?: { url?: string }; code?: string }) {
  // 超时和"真的连不上"要分开说：超时是后端还在算，连不上才是服务没起来。
  const timedOut = error.code === 'ECONNABORTED' || /timeout/i.test(error.message || '')
  const message = timedOut
    ? '后端还在处理（请求超过等待时间），请稍等一会儿刷新看看，不要重复点'
    : extractMessage(error.response?.data?.detail, error.message || '请求失败')
  ElMessage.error(message)

  // 登录接口自身的 401/403 只提示、不跳转（否则整页刷新会把提示冲掉）
  const isLoginRequest = String(error.config?.url ?? '').includes('/admin/auth/login')
  if (error.response?.status === 401 && !isLoginRequest) {
    localStorage.removeItem(ADMIN_TOKEN_KEY)
    localStorage.removeItem(ADMIN_NAME_KEY)
    window.location.href = `${import.meta.env.BASE_URL}login`
  }

  return Promise.reject(error)
}

for (const client of [request, longRequest]) {
  client.interceptors.request.use((config) => attachAuth(config), (error) => Promise.reject(error))
  client.interceptors.response.use((response) => response.data, (error) => handleFailure(error))
}

// Wrapper with proper typing
export function get<T = unknown>(url: string, config?: AxiosRequestConfig): Promise<T> {
  return request.get(url, config) as Promise<T>
}

export function post<T = unknown>(url: string, data?: unknown, config?: AxiosRequestConfig): Promise<T> {
  return request.post(url, data, config) as Promise<T>
}

/** 慢写操作（审批入库等）：同一个鉴权/错误处理，只是等得更久。 */
export function postSlow<T = unknown>(url: string, data?: unknown, config?: AxiosRequestConfig): Promise<T> {
  return longRequest.post(url, data, config) as Promise<T>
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
