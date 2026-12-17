/**
 * 能力画像 API 模块
 * 封装画像数据获取、维度评分查询等接口
 * 画像数据来源于简历解析，通过 resume 端点获取
 * 对应后端 API: /api/v1/resume/latest, /api/v1/resume/{id}
 *
 * 错误提示约定：本模块的请求统一 `silent: true`（页面自己给内联错误/提示），
 * 避免「拦截器弹一次 + 页面再弹一次」的双 toast。
 */

import request from './request'

// ==================== 类型定义 ====================

/** 五层能力画像数据 */
export interface AbilityProfileData {
  intention: Record<string, any>       // 意向层：目标行业/岗位/薪资/城市
  traits: Record<string, any>          // 特质层：性格/擅长方向/价值观
  practice: Record<string, any>        // 实践层：实习/项目/竞赛/校园
  soft_skills: Record<string, any>     // 软技能层：沟通/抗压/学习/创新/协作
  hard_skills: Record<string, any>     // 硬技能层：专业技能/证书/学历/成绩
}

/** 维度评分项 */
export interface DimensionScoreItem {
  top_dimension: string       // 顶层维度（中文）
  sub_dimension: string       // 子维度（中文）
  score: number               // 评分（1-10）
  weight: number              // 权重
}

/** 雷达图数据 */
export interface RadarOption {
  indicators: { name: string; max: number }[]
  values: number[]
  /** 六维全空时后端为 null（不给 0） */
  total_score?: number | null
}

/** 简历状态响应（含画像关联） */
export interface ResumeStatusResponse {
  resume_id: number
  status: string
  error_message: string | null
  profile_id: number | null
  created_at: string
  updated_at: string
}

/** 简历详情响应（含解析数据） */
export interface ResumeDetailResponse {
  resume_id: number
  file_name: string
  status: string
  page_count: number | null
  parsed_data: Record<string, any>  // 包含五层画像 + 维度评分
  profile_id: number | null
  error_message: string | null
  created_at: string
  updated_at: string
}

/** POST /resume/upload 返回（解析-only） */
export interface UploadParseResult {
  resume_id: number
  status: string                 // "parsed" | "parsed_blank"
  five_layers: AbilityProfileData | null
  dimension_scoring: DimensionScoring | null
  /** 评分量表版本（2026-10-25 十分制）：回填表单时一并带回，快照据此冻结口径 */
  rubric_version?: string | null
  /** 非致命警告（C 方案）：如"N 个维度没有证据"，显示给用户但不阻塞 */
  warning?: string | null
  /** 证据池（C 方案）：确认画像时随表单回传，快照据此冻结 */
  evidence_pool?: EvidenceItem[] | null
  /** 打分可观测信息（非空维/失败维/闸门违规），仅用于提示与排障 */
  scoring_meta?: Record<string, any> | null
}

/** 证据条目（后端 EvidenceItem） */
export interface EvidenceItem {
  id: string
  type: string
  title?: string
  text: string
  skills?: string[]
  supports_dimensions?: string[]
  /** 来自五层哪一块（如 `practice.work_experiences[0]`） */
  source_layer?: string | null
  source?: 'resume' | 'user_supplement'
}

/** 六维评分子项（TOP_DIMENSIONS 之一） */
export interface SubDimensionScores {
  /** 1–10，一位小数；`null` = 该维在简历里没有可指认证据（不是 0 分） */
  score: number | null
  sub_dimensions: Record<string, number | null>
  /** 该维分数引用的证据池条目 id（C 方案） */
  evidence_refs?: string[]
  /** 打分依据的关键摘句 */
  snippet?: string | null
  /** 打分理由（只说明依据与锚点） */
  reason?: string | null
  /** 该维状态：ok / 无证据 / 打分失败 / 用户声明暂时没有 */
  status?: 'ok' | 'no_evidence' | 'failed' | 'declared_absent'
  model?: string | null
}

/** 六维评分（后端 DimensionScoring 契约） */
export interface DimensionScoring {
  profile_type: string
  /** 六维非空值的等权平均；六维全空时为 null（后端不再输出 0） */
  total_dim_score: number | null
  dimensions: Record<string, SubDimensionScores | null>
}

/** GET/PUT /profile（resume_form 单一权威来源） */
export interface ProfileResponse {
  resume_form: Record<string, any>
}

/** POST /profile/snapshot */
export interface SnapshotCreateResponse {
  task_id: string
}

/** GET /profile/snapshot/{task_id} 轮询 */
export interface SnapshotPollResponse {
  status: string                 // "running" | "done" | "failed"
  message: string | null
  snapshot_id: number | null
}

/** GET /profile/snapshots 列表项 */
export interface SnapshotSummary {
  id: number
  serial_no: string
  description: string
  created_at: string
}

/** GET /profile/snapshots/{id} 详情（永不返回 embedding 向量） */
export interface SnapshotDetail {
  id: number
  serial_no: string
  description: string
  created_at: string
  form: Record<string, any>
  five_layers: Record<string, any>
  dimension_scores: Record<string, any>
  /** 证据池（冻结于快照；旧快照/single 模式为 []） */
  evidence_pool?: EvidenceItem[]
  has_embedding: boolean
}

/** 轮询结果（视图层用；非后端响应体） */
export type SnapshotPollResult =
  | { ok: true; snapshotId: number }
  | { ok: false; message: string }

/** 缺失维度的一个待填字段（后端下发的 widget 提示） */
export interface GapField {
  key: string
  label: string
  widget: string
  required?: boolean
  entry_fields?: { key: string; label: string }[]
}

/** 缺失维度 + 要填什么 + 「暂时没有」文案 */
export interface PortraitGap {
  dimension: string
  layer: string
  hint: string
  fields: GapField[]
  declared_absent_label: string
}

/** GET /resume/{id}/portrait-gaps */
export interface PortraitGaps {
  resume_id: number
  /** 每个维度要么有分、要么被显式声明「暂时没有」 */
  complete: boolean
  /** 六维全空且无声明（扫描件等）→ 应引导重传而不是手工填 */
  blank: boolean
  scored: Record<string, number>
  declared_absent: string[]
  missing: PortraitGap[]
  rubric_version: string | null
}

/** POST /resume/{id}/supplement：新的 gaps + 可直接回填表单的解析结果 */
export interface SupplementResult extends PortraitGaps {
  five_layers: AbilityProfileData | null
  dimension_scoring: DimensionScoring | null
  /** 本轮真的被重评的维度 */
  rescored: string[]
  /** 降级提示：评分服务不可用时，内容已保存、该维仍缺 */
  warning?: string | null
  /** 因「本轮同时填了内容」而被忽略的「暂时没有」声明 */
  ignored_declared_absent?: string[]
}

// ==================== API 方法 ====================

export const profileApi = {
  /**
   * 获取最新简历状态（含 profile_id）
   * GET /api/v1/resume/latest
   */
  getLatestResume: (): Promise<ResumeStatusResponse> =>
    request.get<ResumeStatusResponse, ResumeStatusResponse>('/resume/latest', { silent: true }),

  /**
   * 获取简历详情（含 parsed_data 五层画像）
   * GET /api/v1/resume/{resume_id}
   */
  getResumeDetail: (resumeId: number): Promise<ResumeDetailResponse> =>
    request.get<ResumeDetailResponse, ResumeDetailResponse>(`/resume/${resumeId}`, { silent: true }),

  /**
   * 获取雷达图数据
   * GET /api/v1/resume/{resume_id}/radar
   * 返回 { indicators, values, total_score }（可直接喂给 <RadarChart :data>）
   */
  getRadarData: (resumeId: number): Promise<RadarOption> =>
    request.get<RadarOption, RadarOption>(`/resume/${resumeId}/radar`, { silent: true }),

  /**
   * 上传简历并解析（解析-only，后端同步返回结果）
   * POST /api/v1/resume/upload
   * ⚠️ 后端仅接受 PDF（校验后缀 + %PDF magic + max_upload_size_mb）
   *
   * ⚠️⚠️ 这一次请求**必须单独放宽超时**：后端是**同步解析**（LLM 跑完才返回），
   * split 模式含 6 维并发打分 + 单维重试，实测可超 150 秒；后端上限已调到 300s，
   * 这里设 330s 保证客户端不会先断（S13）。
   *
   * 同一份已解析过的 PDF 默认返回 409（RESUME_ALREADY_PARSED）；用户选择
   * 「新增一条」时传 `force: true`（新建一条记录，旧记录保留），选择「覆盖已有」
   * 时传 `overwrite: true`（复用原记录原地覆盖，解析失败保留旧记录）。
   */
  uploadResumeForParse: (
    file: File,
    options?: { force?: boolean; overwrite?: boolean },
  ): Promise<UploadParseResult> => {
    const fd = new FormData()
    fd.append('file', file)
    if (options?.force) fd.append('force', 'true')
    if (options?.overwrite) fd.append('overwrite', 'true')
    return request.post<UploadParseResult, UploadParseResult>('/resume/upload', fd, {
      timeout: 330000,
      silent: true,
    })
  },

  /**
   * 读取 resume_form（单一权威来源）
   * GET /api/v1/profile
   */
  getProfile: (): Promise<ProfileResponse> =>
    request.get<ProfileResponse, ProfileResponse>('/profile', { silent: true }),

  /**
   * 整表覆盖 resume_form
   * PUT /api/v1/profile
   */
  updateProfile: (resumeForm: Record<string, any>): Promise<ProfileResponse> =>
    request.put<ProfileResponse, ProfileResponse>('/profile', { resume_form: resumeForm }, { silent: true }),

  /**
   * 发起异步快照生成，返回 task_id
   * POST /api/v1/profile/snapshot
   */
  createSnapshot: (): Promise<SnapshotCreateResponse> =>
    request.post<SnapshotCreateResponse, SnapshotCreateResponse>('/profile/snapshot', undefined, { silent: true }),

  /**
   * 轮询快照任务直到 done/failed 或超时
   * GET /api/v1/profile/snapshot/{task_id}
   * @param timeoutSec 总超时秒数（默认 20）
   * @param intervalMs 轮询间隔毫秒（默认 1000）
   * @param signal 取消信号（页面卸载时中止，避免离开后仍打 20 次请求）
   */
  pollSnapshot: async (
    taskId: string,
    timeoutSec = 20,
    intervalMs = 1000,
    signal?: AbortSignal,
  ): Promise<SnapshotPollResult> => {
    const deadline = Date.now() + timeoutSec * 1000
    while (Date.now() < deadline) {
      if (signal?.aborted) return { ok: false, message: '已取消' }
      const res = await request.get<SnapshotPollResponse, SnapshotPollResponse>(`/profile/snapshot/${taskId}`, {
        signal,
        silent: true,
      })
      if (res.status === 'done') {
        if (res.snapshot_id == null) return { ok: false, message: '快照任务完成但缺少 snapshot_id' }
        return { ok: true, snapshotId: res.snapshot_id }
      }
      if (res.status === 'failed') {
        return { ok: false, message: res.message || '快照生成失败' }
      }
      await new Promise(resolve => setTimeout(resolve, intervalMs))
    }
    return { ok: false, message: `快照生成超时（${timeoutSec}s）` }
  },

  /**
   * 快照列表（倒序）
   * GET /api/v1/profile/snapshots
   */
  getSnapshots: (): Promise<SnapshotSummary[]> =>
    request.get<SnapshotSummary[], SnapshotSummary[]>('/profile/snapshots', { silent: true }),

  /**
   * 快照详情
   * GET /api/v1/profile/snapshots/{id}
   */
  getSnapshotDetail: (snapshotId: number): Promise<SnapshotDetail> =>
    request.get<SnapshotDetail, SnapshotDetail>(`/profile/snapshots/${snapshotId}`, { silent: true }),

  /**
   * 画像还缺哪些维度、每一维要填什么（Step 13）
   * GET /api/v1/resume/{resumeId}/portrait-gaps
   */
  getPortraitGaps: (resumeId: number): Promise<PortraitGaps> =>
    request.get<PortraitGaps, PortraitGaps>(`/resume/${resumeId}/portrait-gaps`, { silent: true }),

  /**
   * 提交补充：填内容 → 只重评这些维；勾「暂时没有」→ 只记声明、不调模型
   * POST /api/v1/resume/{resumeId}/supplement
   */
  submitSupplement: (
    resumeId: number,
    payload: { items?: Record<string, Record<string, any>>; declared_absent?: string[] },
  ): Promise<SupplementResult> =>
    request.post<SupplementResult, SupplementResult>(`/resume/${resumeId}/supplement`, payload, {
      // 补齐维度会触发 LLM 重评，耗时可能超过默认 30s：和报告生成一样单独放宽到 180s
      timeout: 180000,
      silent: true,
    }),
}
