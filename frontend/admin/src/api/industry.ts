import { del, get, patch, post, postSlow } from './request'

export interface Industry {
  code: string
  name: string
  aliases: string[]
  level: number
  parent_code?: string | null
  is_active: boolean
  created_at: string
  updated_at: string
}

export interface JobFamily {
  id: number
  industry_code: string
  title: string
  title_key: string
  aliases: string[]
  source: string
  status: string
  sample_target: number
  priority: number
  is_active: boolean
  notes?: string | null
  /** 1=大类（如前端开发） 2=细分（如 Web前端） */
  level?: number
  parent_id?: number | null
  created_at: string
  updated_at: string
}

/** 岗位树节点：大类 children 是细分；id=null 且 is_virtual 是「未归类」文件夹 */
export interface FamilyTreeNode {
  id: number | null
  title: string
  level: number
  parent_id: number | null
  industry_code: string
  status: string
  aliases: string[]
  sample_target: number
  priority: number
  is_active: boolean
  is_virtual: boolean
  profile_count: number
  child_count: number
  children: FamilyTreeNode[]
}

export interface FamilyTreeResponse {
  total_families: number
  categories: number
  unassigned: number
  items: FamilyTreeNode[]
}

export interface AutoClassifyResult {
  created_categories: number
  assigned: number
  remaining: number
  note: string
  tree: FamilyTreeResponse
}

export interface CategoryRollupResult {
  categories: number
  rolled: number
  skipped: number
  linked_profiles: number
  backfilled_family_ids: number
  skipped_reasons: string[]
}

export interface IndustryClassifyItem {
  industry_code: string
  name: string
  created_categories: number
  assigned: number
  remaining: number
  note: string
  error: string
}

export interface ClassifyAllResult {
  industries: IndustryClassifyItem[]
  total_created: number
  total_assigned: number
  failed: number
  rollup: CategoryRollupResult
}

export function listIndustries(includeInactive = false) {
  return get<{ total: number; items: Industry[] }>('/v1/admin/collect/industries', {
    params: { include_inactive: includeInactive },
  })
}

export function createIndustry(data: { code: string; name: string; aliases?: string[] }) {
  return post<Industry>('/v1/admin/collect/industries', data)
}

export function updateIndustry(code: string, data: Partial<Industry>) {
  return patch<Industry>(`/v1/admin/collect/industries/${code}`, data)
}

export function deleteIndustry(code: string) {
  return del(`/v1/admin/collect/industries/${code}`)
}

export function listFamilies(params?: { industry_code?: string; status?: string }) {
  return get<{ total: number; items: JobFamily[] }>('/v1/admin/collect/families', { params })
}

export function createFamily(data: {
  industry_code: string
  title: string
  aliases?: string[]
  sample_target?: number
  level?: number
  parent_id?: number | null
}) {
  return post<JobFamily>('/v1/admin/collect/families', data)
}

export function updateFamily(id: number, data: Partial<JobFamily>) {
  return patch<JobFamily>(`/v1/admin/collect/families/${id}`, data)
}

export function getFamilyTree(industry_code: string) {
  return get<FamilyTreeResponse>('/v1/admin/collect/families/tree', { params: { industry_code } })
}

/** 让模型把「未归类」的岗位族归到大类下（模型不可用时后端返回 503，不伪造归类）。 */
export function autoClassifyFamilies(industry_code: string) {
  return post<AutoClassifyResult>('/v1/admin/collect/families/auto-classify', { industry_code })
}

/** 一键处理：逐个行业 AI 归类（有未归类的），再统一重算大类汇总画像。不传 = 全部启用行业 */
export function classifyAllFamilies(industry_codes?: string[]) {
  return post<ClassifyAllResult>('/v1/admin/collect/families/classify-all', {
    industry_codes: industry_codes ?? null,
  })
}

/** 重算大类汇总画像（不传行业 = 全部大类；顺带回填存量画像的细分族归属） */
export function rollupFamilies(industry_code?: string | null) {
  return post<CategoryRollupResult>('/v1/admin/collect/families/rollup', {
    industry_code: industry_code ?? null,
  })
}

export function deleteFamily(id: number) {
  return del(`/v1/admin/collect/families/${id}`)
}

export function generateFamilies(industry_code: string, limit = 10) {
  return post<{ total: number; items: JobFamily[] }>('/v1/admin/collect/families/generate', {
    industry_code,
    limit,
  })
}

export function bulkApproveFamilies(family_ids: number[]) {
  return post<{ total: number; items: JobFamily[] }>('/v1/admin/collect/families/bulk-approve', {
    family_ids,
  })
}

export interface StagingRow {
  id: number
  task_id: number
  source_url: string
  source_domain?: string | null
  title?: string | null
  company?: string | null
  city?: string | null
  salary?: string | null
  status: string
  reject_code?: string | null
  reject_reason?: string | null
  quality_grade?: string | null
  created_at: string
}

export interface StagingDetail extends StagingRow {
  industry?: string | null
  industry_code?: string | null
  employment_type?: string | null
  description?: string | null
  requirements?: string | null
  posted_at?: string | null
  salary_min_monthly?: number | null
  salary_max_monthly?: number | null
  raw_payload?: Record<string, unknown> | null
}

export interface StagingApproveResult {
  accepted: number
  rejected: number
  skipped: number
  flagged: number
  raw_written: number
  profiles: number
  /** 入库后仍不够 5 条的岗位组：还差什么、差几条（后端按 `aggregate_min_postings` 算） */
  shortages?: { title: string; have: number; need: number }[]
}

export function listStaging(task_id: number, status?: string) {
  return get<{ total: number; counts: Record<string, number>; items: StagingRow[] }>(
    '/v1/admin/collect/staging',
    { params: { task_id, status, limit: 200 } },
  )
}

/** 审核看板：单条样本的岗位全文（列表里不带 description）。 */
export function getStaging(id: number) {
  return get<StagingDetail>(`/v1/admin/collect/staging/${id}`)
}

export interface PendingReviewTask {
  task_id: number
  task_key: string | null
  task_type: string | null
  status: string | null
  count: number
  oldest_at: string | null
}

/** 待审队列：按 staged 样本行统计，失败/已完成遗留的样本也能看到。 */
export function getPendingReview() {
  return get<{ total_tasks: number; total_samples: number; tasks: PendingReviewTask[] }>(
    '/v1/admin/collect/staging/pending',
  )
}

export interface BossLoginState {
  logged_in: boolean
  cookie_count: number
  updated_at: string | null
  /** none / waiting / logged_in / error / expired / closed */
  window: string
  window_message: string
  window_since: string | null
  /** 宿主机登录桥是否在线（决定「登录 BOSS」按钮能不能真的弹窗） */
  bridge: boolean
  hint: string
}

/** BOSS 登录态：Cookie 文件 + 登录窗口状态 + 登录桥是否在线。 */
export function getBossLogin() {
  return get<BossLoginState>('/v1/admin/collect/browser/login')
}

/** 让宿主机弹出 BOSS 登录窗口（容器弹不出可见窗口，只能由宿主机进程做）。 */
export function startBossLogin() {
  return post<{ ok: boolean; hint: string }>('/v1/admin/collect/browser/login', {})
}

/** 入库作业：后端把"LLM 抽取 + 向量化 + 聚合"放到后台跑，前端轮询这个。 */
export interface ApproveJob {
  job_id: string
  /** running / done / failed */
  state: string
  total: number
  accepted: number
  rejected: number
  skipped: number
  flagged: number
  raw_written: number
  /** 入库后仍不够 5 条的岗位组：方便在提示里直接说"会计还差 2 条" */
  shortages?: { title: string; have: number; need: number }[]
  message: string
  elapsed: number
}

/** 提交审批后的即时回执：`job_id` 用于轮询；`started=false` 表示复用了正在跑的作业。 */
export interface ApproveStart extends Partial<ApproveJob> {
  queued: boolean
  started?: boolean
  job_id: string
  message: string
}

/**
 * `manual` 默认 true：管理端点「通过」= 人的判断优先，不再被岗位类型门禁改判。
 *
 * 默认走后端后台作业（一批 20 多条要 1~6 分钟）：接口本身几百毫秒就返回，
 * 不再出现"30 秒超时 → 以为没成功 → 再点一次 → 同一批并发入库"。
 */
export function approveStaging(ids: number[], manual = true) {
  return postSlow<ApproveStart>('/v1/admin/collect/staging/approve', { ids, manual })
}

/** 查入库作业进度（前端 2 秒轮询一次）。 */
export function getApproveJob(jobId: string) {
  return get<ApproveJob>(`/v1/admin/collect/staging/approve/jobs/${jobId}`)
}

export function rejectStaging(ids: number[], reason = 'manual') {
  return postSlow<StagingApproveResult>('/v1/admin/collect/staging/reject', { ids, reason })
}
