import { defineStore } from 'pinia'
import { ref } from 'vue'
import { authApi, clearToken, getToken, setToken, type UserInfo } from '../api/auth'
import { useJourneyStore } from './journey'

/** 用户信息落 sessionStorage：刷新页面不丢「未登录/我」的显示（token 在 localStorage） */
const USER_INFO_KEY = 'user.info'

function readCachedUser(): UserInfo | null {
  try {
    const raw = sessionStorage.getItem(USER_INFO_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw) as UserInfo | null
    return parsed && typeof parsed.id === 'number' ? parsed : null
  } catch {
    return null
  }
}

function writeCachedUser(user: UserInfo | null): void {
  try {
    if (user) sessionStorage.setItem(USER_INFO_KEY, JSON.stringify(user))
    else sessionStorage.removeItem(USER_INFO_KEY)
  } catch {
    /* 隐私模式等场景忽略：缓存失败不影响登录态 */
  }
}

export const useUserStore = defineStore('user', () => {
  const token = ref(getToken())
  const userInfo = ref<UserInfo | null>(readCachedUser())

  async function login(username: string, password: string) {
    const res = await authApi.login({ username, password })
    token.value = res.access_token
    setToken(res.access_token)
    await fetchUserInfo()
  }

  async function register(username: string, password: string, email?: string) {
    const user = await authApi.register({ username, password, email })
    // 注册接口不签发 token，需再用凭据换取；userInfo 用注册返回体兜底
    const res = await authApi.login({ username, password })
    token.value = res.access_token
    setToken(res.access_token)
    userInfo.value = user
    writeCachedUser(user)
  }

  /** 拉当前用户；401 由拦截器统一处理。非 401 失败保留缓存值，避免刷新后显示「未登录」 */
  async function fetchUserInfo() {
    if (!getToken()) {
      userInfo.value = null
      writeCachedUser(null)
      return
    }
    try {
      const user = await authApi.getMe()
      userInfo.value = user
      writeCachedUser(user)
    } catch {
      if (userInfo.value == null) writeCachedUser(null)
    }
  }

  /** 退出：清 token / 用户缓存 / 旅程缓存（路由跳转由调用方负责） */
  function logout() {
    token.value = ''
    userInfo.value = null
    writeCachedUser(null)
    clearToken()
    try {
      useJourneyStore().clearCache()
    } catch {
      /* store 未初始化时忽略 */
    }
  }

  return { token, userInfo, login, register, fetchUserInfo, logout }
})
