import axios from 'axios'
import { ElMessage } from 'element-plus'
import { clearToken } from './auth'

declare module 'axios' {
  export interface AxiosRequestConfig {
    /** true = 不弹全局错误提示（页面自己处理），用于「页面已有内联错误」的场景 */
    silent?: boolean
  }
}

const request = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL || '/api/v1',
  timeout: 30000,
})

/** 后端结构化错误码 → 人话（resume.py / profile.py 的业务码） */
const CODE_MESSAGES: Record<string, string> = {
  RESUME_INVALID_FILE: '文件不是有效的 PDF，请重新导出后再上传',
  RESUME_TOO_LARGE: '文件超过大小上限，请压缩后再上传',
  RESUME_EMPTY_TEXT: '这份 PDF 没有可读取的文字层（可能是扫描件），请换一份可复制文字的简历',
  RESUME_PARSE_FAILED: '简历解析失败，可以稍后重试或换一份简历',
  RESUME_PARSE_TIMEOUT: '简历解析超时，可以稍后重试',
  RESUME_RATE_LIMITED: '上传太频繁了，请稍后再试',
  RESUME_PARSE_IN_PROGRESS: '这份简历正在解析中，请稍后刷新查看结果',
  PORTRAIT_INCOMPLETE: '画像还不完整，请先补全缺失维度',
}

/**
 * 把后端 `detail` 统一转成一句人话。
 * 兼容四种形状：字符串 / 结构化 {code,message} / Pydantic 校验数组 / 空。
 */
export function extractErrorMessage(detail: unknown, fallback = '请求失败'): string {
  if (typeof detail === 'string') return detail.trim() || fallback
  if (Array.isArray(detail)) {
    const first = detail[0] as { msg?: string } | undefined
    if (first?.msg) return first.msg
    return fallback
  }
  if (detail && typeof detail === 'object') {
    const obj = detail as { code?: string; message?: string }
    if (obj.message) return obj.message
    if (obj.code && CODE_MESSAGES[obj.code]) return CODE_MESSAGES[obj.code]
  }
  return fallback
}

/** 从 axios 错误里取人话（页面内联错误用，不再弹 toast） */
export function errorMessageOf(err: unknown, fallback = '请求失败'): string {
  const detail = (err as { response?: { data?: { detail?: unknown } } } | null)?.response?.data?.detail
  return extractErrorMessage(detail, fallback)
}

/** 同一句错误 1.5 秒内只弹一次（防止并发请求同时失败刷屏） */
let lastToast = { message: '', at: 0 }
function toastOnce(message: string): void {
  const now = Date.now()
  if (message === lastToast.message && now - lastToast.at < 1500) return
  lastToast = { message, at: now }
  ElMessage.error(message)
}

/** 401 只跳一次，且带回跳地址；登录/注册页不跳（否则表单错误会被整页刷新吞掉） */
let redirecting = false
function redirectToLogin(): void {
  const { pathname, search } = window.location
  if (pathname.startsWith('/login') || pathname.startsWith('/register')) return
  if (redirecting) return
  redirecting = true
  const redirect = encodeURIComponent(`${pathname}${search}`)
  window.location.assign(`/login?redirect=${redirect}`)
}

request.interceptors.request.use(
  (config) => {
    const token = localStorage.getItem('access_token')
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
    const status = error.response?.status

    // 401：令牌失效 → 清 token + 带回跳地址去登录页（不弹 toast，登录页会给上下文）
    if (status === 401) {
      clearToken()
      redirectToLogin()
      return Promise.reject(error)
    }

    if (!error.config?.silent) {
      const fallback = error.response ? '请求失败' : '网络异常，请检查网络后重试'
      toastOnce(extractErrorMessage(error.response?.data?.detail, fallback))
    }
    return Promise.reject(error)
  },
)

export default request
