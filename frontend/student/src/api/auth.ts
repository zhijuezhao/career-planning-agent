import request from './request'

export interface LoginParams {
  username: string
  password: string
}

export interface RegisterParams {
  username: string
  password: string
  email?: string
  phone?: string
}

export interface UserInfo {
  id: number
  username: string
  email: string | null
  phone: string | null
  role: string
  status: number
  created_at: string
}

export interface TokenResponse {
  access_token: string
  token_type: string
}

export const TOKEN_KEY = 'access_token'

export function setToken(token: string) {
  localStorage.setItem(TOKEN_KEY, token)
}

export function getToken(): string {
  return localStorage.getItem(TOKEN_KEY) || ''
}

export function clearToken(): void {
  localStorage.removeItem(TOKEN_KEY)
}

export const authApi = {
  login: (data: LoginParams) =>
    request.post<TokenResponse, TokenResponse>('/auth/login', data),

  register: (data: RegisterParams) =>
    request.post<UserInfo, UserInfo>('/auth/register', data),

  getMe: () =>
    request.get<UserInfo, UserInfo>('/auth/me'),
}
