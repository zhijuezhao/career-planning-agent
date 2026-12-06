/**
 * 岗位列表 API 模块
 * 封装岗位列表查询、岗位详情获取等接口
 * 对应后端 API: GET /api/v1/jobs
 */

import request from './request'

// ==================== 类型定义 ====================

/** 岗位画像响应 */
export interface JobProfileResponse {
  id: number
  title: string
  industry: string | null
  level: string | null
  hard_skills: Record<string, any> | null
  soft_skills: Record<string, any> | null
  salary_range: string | null
  education_requirement: string | null
  experience_requirement: string | null
  career_path: Record<string, any> | null
  transition_paths: Record<string, any> | null
  requirement_intensity: Record<string, any> | null
  outlook: Record<string, any> | null
  summary: string | null
  source_data_ids: Record<string, any> | null
  /** 所需证书（P4a 回填；可能为 null） */
  certificates?: string[] | null
  /** 在招公司名（学生端接口当前不计算，通常为 null） */
  company_name?: string | null
  /** 在招公司数量（学生端接口当前固定 0） */
  company_count?: number
  created_at: string
  updated_at: string
}

/** 岗位列表响应 */
export interface JobListResponse {
  total: number
  items: JobProfileResponse[]
}

/** 岗位列表查询参数 */
export interface JobListParams {
  skip?: number
  limit?: number
  industry?: string
  level?: string
  keyword?: string
}

/** 一个行业方向（欢迎页扇形牌） */
export interface JobIndustryFacet {
  industry: string
  job_count: number
  /** 占全部岗位比例（0~1，环形仪表用） */
  share: number
  salary_range: string | null
  level_counts: Record<string, number>
  top_companies: string[]
}

/** 全库整体（行业不足 3 张牌时前端补一张「全部方向」牌） */
export interface JobOverallFacet {
  total_jobs: number
  salary_range: string | null
  level_counts: Record<string, number>
  top_companies: string[]
}

/** GET /jobs/facets */
export interface JobFacetsResponse {
  total_jobs: number
  /** P0-2：行业为空的岗位数（不参与 share 分母） */
  unclassified_jobs?: number
  industries: JobIndustryFacet[]
  overall: JobOverallFacet
}

// ==================== API 方法 ====================

export const jobsApi = {
  /**
   * 获取岗位列表
   * GET /api/v1/jobs
   */
  getList: (params?: JobListParams) =>
    request.get<JobListResponse, JobListResponse>('/jobs', { params, silent: true }),

  /**
   * 获取单个岗位详情
   * GET /api/v1/jobs/{job_id}
   */
  getDetail: (jobId: number) =>
    request.get<JobProfileResponse, JobProfileResponse>(`/jobs/${jobId}`, { silent: true }),

  /**
   * 行业方向聚合（欢迎页扇形牌）
   * GET /api/v1/jobs/facets
   */
  getFacets: (limit = 6) =>
    request.get<JobFacetsResponse, JobFacetsResponse>('/jobs/facets', { params: { limit }, silent: true }),
}
