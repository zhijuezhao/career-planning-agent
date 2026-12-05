/**
 * 聊天 API 模块
 * 封装会话管理、消息发送（SSE 流式）等接口
 */

import request, { extractErrorMessage } from './request'
import { clearToken, getToken } from './auth'

// ==================== 类型定义 ====================

/** 聊天会话 */
export interface ChatSession {
  id: string
  title: string | null
  created_at: string
  updated_at: string
}

/** 可视化载荷（契约见后端 app/core/chat/viz.py：kind=radar|bar|line|pie|table） */
export interface ChatViz {
  kind: string
  [key: string]: unknown
}

/** 引用溯源（契约见后端 app/core/chat/sources.py：kind=job|snapshot|tool|aggregate） */
export interface ChatSource {
  kind: string
  id?: number
  title?: string
  name?: string
  total?: number
  version?: number
}

/** 聊天消息 */
export interface ChatMessage {
  id: number
  role: 'user' | 'assistant'
  content: string
  created_at: string
  /** 图表载荷（刷新后仍在：后端已落库） */
  viz?: ChatViz[] | null
  /** 引用溯源 */
  sources?: ChatSource[] | null
}

/** 会话列表响应 */
export interface ChatSessionListResponse {
  total: number
  items: ChatSession[]
}

/** 会话详情（含消息历史） */
export interface ChatSessionDetail {
  id: string
  title: string | null
  messages: ChatMessage[]
  created_at: string
  updated_at: string
}

/** 创建会话请求 */
export interface ChatSessionCreateReq {
  title?: string
}

/** 发送消息请求 */
export interface ChatSendReq {
  content: string
}

/** SSE 流式回调集合 */
export interface ChatStreamCallbacks {
  onToken: (text: string) => void
  onDone: (data: { session_id: string; message_id: number }) => void
  onError: (error: string) => void
  /** 模型调用工具的进度（后端 agent 发 `tool` 事件时才有；老后端不发则不会触发） */
  onTool?: (info: { phase: 'start' | 'end'; name: string }) => void
  /** 可视化载荷：一条消息可以多次触发（每张图一次） */
  onViz?: (viz: ChatViz) => void
  /** 后端的结构化提示（P1-7）：如知识库为空，由前端统一渲染，不依赖模型正文 */
  onNotice?: (notice: { level: string; text: string }) => void
}

// ==================== API 方法 ====================

/**
 * 创建新会话
 */
export function createSession(data: ChatSessionCreateReq) {
  return request.post<ChatSession, ChatSession>('/chat/sessions', data, { silent: true })
}

/**
 * 获取当前用户的会话列表
 */
export function listSessions(params?: { skip?: number; limit?: number }) {
  return request.get<ChatSessionListResponse, ChatSessionListResponse>('/chat/sessions', { params, silent: true })
}

/**
 * 获取会话详情（含消息历史）
 */
export function getSessionDetail(sessionId: string) {
  return request.get<ChatSessionDetail, ChatSessionDetail>(`/chat/sessions/${sessionId}`, { silent: true })
}

/**
 * 删除会话
 */
export function deleteSession(sessionId: string) {
  return request.delete(`/chat/sessions/${sessionId}`, { silent: true })
}

/** SSE 不走 axios 拦截器：401 需要在这里自己处理（清 token + 回登录并带上回跳） */
function handleStreamAuthFailure(): void {
  clearToken()
  const { pathname, search } = window.location
  if (pathname.startsWith('/login') || pathname.startsWith('/register')) return
  const redirect = encodeURIComponent(`${pathname}${search}`)
  window.location.assign(`/login?redirect=${redirect}`)
}

/**
 * 发送消息（SSE流式响应）
 * 使用 fetch API 原生支持流式读取
 * @param sessionId 会话ID
 * @param content 消息内容
 * @param callbacks 流式回调
 * @returns AbortController 用于取消请求
 */
export function sendMessage(
  sessionId: string,
  content: string,
  callbacks: ChatStreamCallbacks
): AbortController {
  const controller = new AbortController()
  const token = getToken()

  ;(async () => {
    try {
      const response = await fetch(
        `${import.meta.env.VITE_API_BASE_URL || '/api/v1'}/chat/sessions/${sessionId}/messages`,
        {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            Authorization: `Bearer ${token}`,
          },
          body: JSON.stringify({ content }),
          signal: controller.signal,
        }
      )

      if (!response.ok) {
        if (response.status === 401) {
          handleStreamAuthFailure()
          callbacks.onError('登录已过期，请重新登录')
          return
        }
        const errorData = await response.json().catch(() => ({}))
        callbacks.onError(
          extractErrorMessage(errorData?.detail, `请求失败 (${response.status})`)
        )
        return
      }

      const reader = response.body?.getReader()
      if (!reader) {
        callbacks.onError('无法读取响应流')
        return
      }

      const decoder = new TextDecoder('utf-8')
      let buffer = ''

      const consume = (chunk: string) => {
        buffer += chunk
        const lines = buffer.split('\n')
        buffer = lines.pop() || '' // 最后一行可能不完整，保留到下次
        for (const raw of lines) {
          const line = raw.trim()
          if (!line.startsWith('data:')) continue
          const payload = line.slice(5).trim() // 兼容 `data:` 与 `data: `
          if (!payload) continue
          try {
            handleSSEEvent(JSON.parse(payload), callbacks)
          } catch {
            // 忽略解析失败的行（可能是心跳/注释）
          }
        }
      }

      while (true) {
        const { done, value } = await reader.read()
        if (done) break
        consume(decoder.decode(value, { stream: true }))
      }
      // EOF：把解码器与缓冲区里剩下的最后一个事件冲刷出来（否则尾包会丢）
      consume(decoder.decode())
      if (buffer.trim()) {
        const line = buffer.trim()
        if (line.startsWith('data:')) {
          const payload = line.slice(5).trim()
          if (payload) {
            try {
              handleSSEEvent(JSON.parse(payload), callbacks)
            } catch {
              /* 忽略 */
            }
          }
        }
      }
    } catch (err: any) {
      if (err.name === 'AbortError') return // 用户主动取消
      callbacks.onError(err?.message || '网络错误')
    }
  })()

  return controller
}

/**
 * 解析SSE事件数据
 */
function handleSSEEvent(data: any, callbacks: ChatStreamCallbacks) {
  switch (data?.type) {
    case 'token':
      callbacks.onToken(data.content)
      break
    case 'tool':
      // 模型正在/刚调用完某个工具（phase: start | end）
      callbacks.onTool?.({ phase: data.phase, name: data.name })
      break
    case 'viz':
      // 可视化载荷：{type:'viz', kind:'radar', ...}，去掉 type 后交给渲染层
      {
        const { type: _type, ...viz } = data
        callbacks.onViz?.(viz as ChatViz)
      }
      break
    case 'notice':
      callbacks.onNotice?.({ level: data.level || 'warn', text: data.text || '' })
      break
    case 'done':
      callbacks.onDone({ session_id: data.session_id, message_id: data.message_id })
      break
    case 'error':
      callbacks.onError(data.content)
      break
    default:
      // 未知事件类型：忽略（向后兼容）
      break
  }
}
