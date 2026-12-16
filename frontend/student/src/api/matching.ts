/**
 * 人岗匹配 API 模块（成长旅程新契约）
 * 对应后端 API: POST /api/v1/matching/run
 *
 * 契约要点（Task 5 后端实现，逐字核对 job_matcher.compute_match_score）：
 * - match_score / vector_similarity / dimension_score / match_ratio 均为 **0~1** 比例值
 * - dimension_matches[维度] = { user_score, job_score, weight, match_ratio }
 * - results 恰 3 项（后端 results[:3]），total 为完整排名条数
 */

import request from './request'

// ==================== 类型定义 ====================

/** 单维度匹配详情（0~1 比例值） */
export interface DimensionMatchDetail {
  user_score: number
  job_score: number
  weight: number
  match_ratio: number
}

/** 匹配分析 */
export interface MatchAnalysis {
  vector_similarity: number
  dimension_score: number
  dimension_matches: Record<string, DimensionMatchDetail>
  weights_used: Record<string, number>
  /** 兜底级别（2026-10-24）：relaxed_distance / rule_only / catalog；正常命中为 null */
  fallback?: string | null
  /** 为什么降级、分数上限为什么更低 */
  fallback_note?: string | null
}

/** 匹配结果项 */
export interface MatchResultItem {
  job_profile_id: number
  match_score: number
  distance: number
  analysis: MatchAnalysis
  /** 岗位二级树：命中细分画像后带出的岗位标题 / 大类 / 细分 / 路径 [大类, 细分] */
  job_title?: string | null
  category_title?: string | null
  specialty_title?: string | null
  path?: string[]
}

/** 匹配执行请求 */
export interface MatchRunRequest {
  profile_snapshot_id: number
  top_k?: number
  max_distance?: number
}

/** 匹配执行响应（results 最多 3 项） */
export interface MatchRunResponse {
  user_id: number
  profile_snapshot_id: number
  total: number
  results: MatchResultItem[]
  /**
   * 本次是否走了兜底（2026-10-24）：
   * null = 主路径正常命中；否则是降级级别（relaxed_distance / rule_only / catalog）。
   * 前端必须据此提示"这是降级结果"，不能让低分看起来像正常结论。
   */
  fallback?: string | null
  /**
   * 严格模式下的量程不一致拒绝（2026-10-25 十分制）：
   * true 时 results 必为空，`message` 说明原因，前端要提示"重新生成画像"而不是显示 0 个岗位。
   */
  scale_mismatch?: boolean
  message?: string | null
}

/** 已落库的一条匹配明细 */
export interface MatchRecordItem {
  job_profile_id: number
  job_title?: string | null
  /** 0~1 的匹配分；单条失败时为 null */
  score: number | null
  rank: number
  status: string
  analysis?: Record<string, any> | null
  rubric_version?: string | null
  matched_at?: string | null
  /** 岗位二级树：大类 / 细分 / 路径 [大类, 细分] */
  category_title?: string | null
  specialty_title?: string | null
  path?: string[]
}

/** GET /matching/snapshots/{id}/records */
export interface MatchRecordListResponse {
  profile_snapshot_id: number
  total: number
  items: MatchRecordItem[]
}

// ==================== API 方法 ====================

export const matchingApi = {
  /**
   * 执行人岗匹配（读快照 embedding + 冻结六维分数）
   * POST /api/v1/matching/run
   * @param profileSnapshotId 快照 ID
   * @param topK 候选池大小（后端截取 top3 返回）
   */
  runMatch: (profileSnapshotId: number, topK = 10): Promise<MatchRunResponse> =>
    request.post<MatchRunResponse, MatchRunResponse>(
      '/matching/run',
      {
        profile_snapshot_id: profileSnapshotId,
        top_k: topK,
      },
      { silent: true },
    ),

  /**
   * 读取某个快照最近一次匹配的落库明细（只读，零 LLM 成本）
   * GET /api/v1/matching/snapshots/{snapshot_id}/records
   */
  getRecords: (snapshotId: number): Promise<MatchRecordListResponse> =>
    request.get<MatchRecordListResponse, MatchRecordListResponse>(`/matching/snapshots/${snapshotId}/records`, {
      silent: true,
    }),
}
