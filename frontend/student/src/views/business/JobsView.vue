<script setup lang="ts">
/**
 * 业务区 · 岗位库（S8）
 * 数据源：GET /jobs（分页 + 行业/层级/关键词）、GET /jobs/{id}（右侧详情）、GET /jobs/facets（行业全量）
 * 说明：学生端岗位响应没有 company/city 字段，也没有「逐维要求」，因此不展示公司/城市与六维对标条；
 *       六维对标在匹配完成后由选岗/策略页给出（真实数据）。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Briefcase, Refresh, Search, WarningFilled } from '@element-plus/icons-vue'
import EmptyState from '@/components/EmptyState.vue'
import { jobsApi, type JobProfileResponse, type JobIndustryFacet } from '@/api/jobs'
import { matchingApi } from '@/api/matching'
import { useJourneyStore } from '@/stores/journey'

const PAGE_SIZE = 10
/** 与后端 level 枚举一致（初级/中级/高级/不限） */
const LEVELS = ['初级', '中级', '高级', '不限']

const router = useRouter()
const journey = useJourneyStore()

const loading = ref(true)
const error = ref('')
const items = ref<JobProfileResponse[]>([])
const total = ref(0)
const page = ref(1)
const keyword = ref('')
const industry = ref('')
const level = ref('')

/** 行业全量（来自 facets，带岗位数）；接口不可用时退回当前页聚合 */
const industries = ref<JobIndustryFacet[]>([])
const industryFallback = ref(false)

const detail = ref<JobProfileResponse | null>(null)
const detailLoading = ref(false)
const detailError = ref('')
const selectedId = ref<number | null>(null)

let listSeq = 0
let detailSeq = 0

/** 最近一次匹配的分数（job_profile_id → 0~100）；没有匹配记录时为空 */
const matchScores = ref<Record<number, number>>({})
const matchSnapshotId = ref<number | null>(null)

async function loadMatches(): Promise<void> {
  let snapshotId = journey.snapshotId
  if (snapshotId == null) {
    try {
      await journey.fetchStatus()
    } catch {
      /* 离线忽略 */
    }
    snapshotId = journey.snapshotId
  }
  if (snapshotId == null) return
  matchSnapshotId.value = snapshotId
  try {
    const res = await matchingApi.getRecords(snapshotId)
    const scores: Record<number, number> = {}
    for (const item of res.items) {
      if (item.status === 'success' && item.score != null) {
        scores[item.job_profile_id] = Math.round(item.score * 100)
      }
    }
    matchScores.value = scores
  } catch {
    matchScores.value = {}
  }
}

const industryOptions = computed(() => {
  if (industries.value.length) {
    return industries.value.map(f => ({ value: f.industry, count: f.job_count }))
  }
  const set = new Set<string>()
  items.value.forEach(j => { if (j.industry) set.add(j.industry) })
  return Array.from(set).map(value => ({ value, count: null as number | null }))
})

const hasFilters = computed(() => !!(keyword.value.trim() || industry.value || level.value))

function formatScalar(value: unknown): string {
  if (typeof value === 'string') return value.trim()
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  return ''
}

function formatValue(value: unknown): string {
  if (value == null) return ''
  const scalar = formatScalar(value)
  if (scalar) return scalar
  if (Array.isArray(value)) return value.map(v => formatValue(v)).filter(Boolean).join('、')
  if (typeof value === 'object') {
    return Object.entries(value as Record<string, unknown>)
      .map(([k, v]) => {
        const text = formatValue(v)
        return text ? `${k}：${text}` : ''
      })
      .filter(Boolean)
      .join('；')
  }
  return ''
}

/** 技能标签：只取语义字段（tags/bonus_tags/certificates/tools/languages），跳过 source、postings 这类元数据 */
function skillTags(value: Record<string, any> | null | undefined, max = 10): string[] {
  if (!value) return []
  if (Array.isArray(value)) {
    return value.map(item => formatValue(item)).filter(Boolean).slice(0, max)
  }
  const tagKeys = ['tags', 'bonus_tags', 'certificates', 'tools', 'languages']
  const tags: string[] = []
  for (const key of tagKeys) {
    const raw = (value as Record<string, unknown>)[key]
    if (!Array.isArray(raw)) continue
    for (const item of raw) {
      const text = formatValue(item)
      if (text) tags.push(text)
    }
  }
  return tags.slice(0, max)
}

function summaryOf(job: JobProfileResponse | null, max = 96): string {
  const text = (job?.summary ?? '').trim()
  return text.length > max ? `${text.slice(0, max)}…` : text
}

async function loadFacets(): Promise<void> {
  try {
    const res = await jobsApi.getFacets(12)
    industries.value = res.industries
    industryFallback.value = false
  } catch {
    industries.value = []
    industryFallback.value = true
  }
}

async function loadJobs(): Promise<void> {
  const seq = ++listSeq
  loading.value = true
  error.value = ''
  try {
    const res = await jobsApi.getList({
      skip: (page.value - 1) * PAGE_SIZE,
      limit: PAGE_SIZE,
      keyword: keyword.value.trim() || undefined,
      industry: industry.value || undefined,
      level: level.value || undefined,
    })
    if (seq !== listSeq) return
    items.value = res.items ?? []
    total.value = res.total ?? 0
    // 自动选中第一条并拉详情（右栏常驻，不弹抽屉）
    if (items.value.length) {
      const stillExists = items.value.some(j => j.id === selectedId.value)
      if (!stillExists) void selectJob(items.value[0])
    } else {
      selectedId.value = null
      detail.value = null
    }
  } catch {
    if (seq !== listSeq) return
    items.value = []
    total.value = 0
    detail.value = null
    error.value = '岗位列表加载失败，请稍后重试'
  } finally {
    if (seq === listSeq) loading.value = false
  }
}

async function selectJob(job: JobProfileResponse): Promise<void> {
  const seq = ++detailSeq
  selectedId.value = job.id
  detail.value = job   // 先用手头数据渲染，避免右栏空白
  detailError.value = ''
  detailLoading.value = true
  try {
    const full = await jobsApi.getDetail(job.id)
    if (seq === detailSeq) detail.value = full
  } catch {
    if (seq === detailSeq) detailError.value = '详情加载失败，展示的是列表摘要'
  } finally {
    if (seq === detailSeq) detailLoading.value = false
  }
}

onMounted(() => {
  // 欢迎页抽中的方向作为默认筛选：行业 / 层级（真实筛选，不是装饰）
  if (journey.industryPref) industry.value = journey.industryPref
  if (journey.levelPref && LEVELS.includes(journey.levelPref)) level.value = journey.levelPref
  void loadFacets()
  void loadMatches()
  void loadJobs()
})

function search(): void {
  page.value = 1
  void loadJobs()
}

function pickIndustry(value: string): void {
  industry.value = industry.value === value ? '' : value
  page.value = 1
  void loadJobs()
}

function pickLevel(value: string): void {
  level.value = level.value === value ? '' : value
  journey.setLevelPref(level.value)
  page.value = 1
  void loadJobs()
}

function resetFilters(): void {
  keyword.value = ''
  industry.value = ''
  level.value = ''
  journey.setIndustryPref('')
  journey.setLevelPref('')
  page.value = 1
  void loadJobs()
}

function onPageChange(next: number): void {
  page.value = next
  void loadJobs()
}

function goMatch(): void {
  journey.setGuideStep('resume')
  void router.push('/guide/match')
}
</script>

<template>
  <div class="jobs-page">
    <header class="ghead">
      <div>
        <span class="u-kicker">JOB LIBRARY</span>
        <h2 class="u-h1 gtitle">岗位库</h2>
        <p class="gdesc">
          匹配度来自六维逐维加权，不是关键词命中。点击左侧任意岗位，右侧查看岗位画像。
        </p>
      </div>
      <div class="ghead-actions">
        <span class="u-tag">共 {{ total }} 个 · 本页 {{ items.length }}</span>
        <span v-if="matchSnapshotId" class="u-tag u-tag--acc">匹配分来自快照 #{{ matchSnapshotId }}</span>
        <button type="button" class="u-btn u-btn--sec u-btn--sm" @click="goMatch">去匹配岗位</button>
      </div>
    </header>

    <!-- 筛选 -->
    <div class="filter-card">
      <div class="search-row">
        <el-input
          v-model="keyword"
          class="search-input"
          placeholder="按岗位名称搜索"
          clearable
          :prefix-icon="Search"
          @keyup.enter="search"
          @clear="search"
        />
        <button type="button" class="u-btn u-btn--pri u-btn--sm" @click="search">搜索</button>
        <button v-if="hasFilters" type="button" class="u-btn u-btn--ghost u-btn--sm" @click="resetFilters">
          重置
        </button>
      </div>

      <div class="chip-row">
        <span class="chip-label">行业</span>
        <button
          type="button"
          class="u-chip"
          :class="{ 'is-on': !industry }"
          @click="pickIndustry('')"
        >
          全部
        </button>
        <button
          v-for="opt in industryOptions"
          :key="opt.value"
          type="button"
          class="u-chip"
          :class="{ 'is-on': industry === opt.value }"
          @click="pickIndustry(opt.value)"
        >
          {{ opt.value }}<span v-if="opt.count != null" class="chip-count">{{ opt.count }}</span>
        </button>
        <span v-if="industryFallback && !industries.length" class="chip-hint">行业清单来自当前页</span>
      </div>

      <div class="chip-row">
        <span class="chip-label">层级</span>
        <button
          type="button"
          class="u-chip"
          :class="{ 'is-on': !level }"
          @click="pickLevel('')"
        >
          全部
        </button>
        <button
          v-for="opt in LEVELS"
          :key="opt"
          type="button"
          class="u-chip"
          :class="{ 'is-on': level === opt }"
          @click="pickLevel(opt)"
        >
          {{ opt }}
        </button>
      </div>
    </div>

    <div v-if="loading" class="state-box">
      <el-icon class="is-loading" :size="24"><Refresh /></el-icon>
      <p class="state-text">正在加载岗位…</p>
    </div>

    <template v-else>
      <p v-if="error" class="error-note">
        <el-icon><WarningFilled /></el-icon>
        <span>{{ error }}</span>
      </p>

      <EmptyState
        v-else-if="!items.length"
        :icon="Briefcase"
        title="没有符合条件的岗位"
        description="换个关键词或清空筛选再试。"
        show-action
        action-text="清空筛选"
        @action="resetFilters"
      />

      <div v-else class="jobs-body">
        <div class="job-table">
          <div class="table-head">
            <span>岗位 / 行业</span><span>层级</span><span>薪资</span><span class="right">匹配</span>
          </div>
          <button
            v-for="job in items"
            :key="job.id"
            type="button"
            class="jobrow"
            :class="{ 'is-on': job.id === selectedId }"
            @click="selectJob(job)"
          >
            <span class="jr-main">
              <b>{{ job.title }}</b>
              <span>{{ job.industry || '行业未标注' }} · {{ summaryOf(job, 40) || '暂无摘要' }}</span>
            </span>
            <span class="jr-level">{{ job.level || '—' }}</span>
            <span class="jr-salary">{{ job.salary_range || '面议' }}</span>
            <span class="jr-match">
              <b v-if="matchScores[job.id] != null" class="jr-score u-num">{{ matchScores[job.id] }}%</b>
              <span v-else class="u-tag u-tag--muted">未匹配</span>
            </span>
          </button>

          <div class="pager">
            <el-pagination
              layout="prev, pager, next"
              :current-page="page"
              :page-size="PAGE_SIZE"
              :total="total"
              background
              small
              @current-change="onPageChange"
            />
          </div>
        </div>

        <aside class="job-detail" :class="{ 'is-loading': detailLoading }">
          <template v-if="detail">
            <span class="u-kicker">SELECTED</span>
            <h3 class="jd-title">{{ detail.title }}</h3>
            <p class="jd-sub">
              {{ detail.industry || '行业未标注' }} · {{ detail.level || '等级未标注' }} ·
              {{ detail.salary_range || '薪资面议' }}
            </p>

            <div class="jd-kv">
              <div><span>学历要求</span><b>{{ detail.education_requirement || '未标注' }}</b></div>
              <div><span>经验要求</span><b>{{ detail.experience_requirement || '未标注' }}</b></div>
              <div v-if="detail.company_count"><span>在招公司</span><b>{{ detail.company_count }} 家</b></div>
              <div v-if="matchScores[detail.id] != null">
                <span>最近匹配</span><b>{{ matchScores[detail.id] }}%</b>
              </div>
            </div>

            <p v-if="detailError" class="jd-warn">{{ detailError }}</p>

            <div v-if="skillTags(detail.hard_skills).length" class="jd-sec">
              <h4>硬技能</h4>
              <div class="jd-tags">
                <span v-for="tag in skillTags(detail.hard_skills)" :key="tag">{{ tag }}</span>
              </div>
            </div>

            <div v-if="skillTags(detail.soft_skills).length" class="jd-sec">
              <h4>软技能</h4>
              <div class="jd-tags">
                <span v-for="tag in skillTags(detail.soft_skills)" :key="tag">{{ tag }}</span>
              </div>
            </div>

            <div class="jd-sec">
              <h4>岗位画像</h4>
              <p class="jd-summary">{{ detail.summary || '暂无摘要。' }}</p>
            </div>

            <div class="jd-note">
              六维对标（你的分 vs 岗位要求）在完成匹配后展示；这里不做关键词式推断。
            </div>
            <button type="button" class="u-btn u-btn--pri u-btn--sm jd-cta" @click="goMatch">
              去匹配岗位
            </button>
          </template>

          <div v-else class="jd-empty">
            <p>选择左侧岗位查看画像</p>
          </div>
        </aside>
      </div>
    </template>
  </div>
</template>

<style scoped>
.jobs-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.ghead {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}
.gtitle {
  margin: 8px 0 0;
}
.gdesc {
  margin: 8px 0 0;
  max-width: 620px;
  font-size: 13px;
  line-height: 1.9;
  color: var(--ink-2);
}
.ghead-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

/* 筛选 */
.filter-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 14px 16px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface);
}
.search-row {
  display: flex;
  align-items: center;
  gap: 8px;
}
.search-input {
  max-width: 320px;
}
.chip-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}
.chip-label {
  font-size: 10px;
  color: var(--ink-3);
  margin-right: 2px;
}
.chip-count {
  margin-left: 4px;
  font-size: 9px;
  color: var(--ink-3);
}
.chip-hint {
  font-size: 10px;
  color: var(--ink-3);
}

/* 列表 + 详情 */
.jobs-body {
  display: grid;
  grid-template-columns: minmax(0, 1.6fr) minmax(0, 0.9fr);
  gap: 14px;
  align-items: start;
}
.job-table {
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface);
  overflow: hidden;
}
.table-head {
  display: grid;
  grid-template-columns: minmax(0, 1.9fr) 0.6fr 0.8fr 0.7fr;
  gap: 10px;
  padding: 10px 14px;
  border-bottom: 1px solid var(--line);
  font-size: 9.5px;
  letter-spacing: 0.1em;
  color: var(--ink-3);
}
.table-head .right {
  text-align: right;
}
.jobrow {
  display: grid;
  grid-template-columns: minmax(0, 1.9fr) 0.6fr 0.8fr 0.7fr;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 11px 14px;
  border: 0;
  border-bottom: 1px solid var(--line-2);
  background: transparent;
  font-family: inherit;
  text-align: left;
  cursor: pointer;
  transition: background 0.15s;
}
.jobrow:hover {
  background: var(--surface-3);
}
.jobrow.is-on {
  background: var(--acc-soft);
  box-shadow: inset 3px 0 0 var(--acc);
}
.jr-main {
  min-width: 0;
}
.jr-main b {
  display: block;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--ink);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.jr-main span {
  display: block;
  margin-top: 3px;
  font-size: 10px;
  color: var(--ink-3);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.jr-level,
.jr-salary {
  font-size: 10.5px;
  color: var(--ink-2);
}
.jr-match {
  text-align: right;
}
.jr-score {
  font-size: 12px;
  font-weight: 600;
  color: var(--acc);
}
.pager {
  display: flex;
  justify-content: center;
  padding: 10px 0;
}
.state-box {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 12px;
  min-height: 220px;
  color: var(--ink-3);
}
.state-text {
  margin: 0;
  font-size: 12px;
}
.error-note {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0;
  padding: 11px 14px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface-2);
  color: var(--danger);
  font-size: 12px;
}

/* 右侧详情 */
.job-detail {
  position: sticky;
  top: 76px;
  max-height: calc(100vh - 100px);
  overflow-y: auto;
  padding: 16px;
  border: 1px solid var(--line);
  border-left: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface);
}
.job-detail.is-loading {
  opacity: 0.85;
}
.jd-title {
  margin: 8px 0 0;
  font-size: 17px;
  font-weight: 700;
  letter-spacing: -0.02em;
  color: var(--ink);
}
.jd-sub {
  margin: 5px 0 0;
  font-size: 10.5px;
  color: var(--ink-3);
}
.jd-kv {
  margin-top: 12px;
  display: flex;
  flex-direction: column;
}
.jd-kv div {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  padding: 7px 0;
  border-bottom: 1px solid var(--line-2);
  font-size: 10.5px;
  color: var(--ink-3);
}
.jd-kv b {
  font-weight: 600;
  color: var(--ink);
  text-align: right;
}
.jd-warn {
  margin: 8px 0 0;
  font-size: 10.5px;
  color: var(--warn);
}
.jd-sec {
  margin-top: 12px;
}
.jd-sec h4 {
  margin: 0 0 6px;
  font-family: var(--font-mono);
  font-size: 8px;
  font-weight: 500;
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--ink-3);
}
.jd-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}
.jd-tags span {
  font-size: 9px;
  padding: 3px 7px;
  border-radius: 999px;
  background: rgba(37, 99, 235, 0.06);
  border: 1px solid rgba(37, 99, 235, 0.12);
  color: #31527f;
}
.jd-summary {
  margin: 0;
  font-size: 10.5px;
  line-height: 1.8;
  color: var(--ink-2);
  white-space: pre-wrap;
  word-break: break-word;
}
.jd-note {
  margin-top: 12px;
  padding: 9px 10px;
  border: 1px dashed var(--line);
  border-radius: var(--r-xs);
  font-size: 9.5px;
  line-height: 1.7;
  color: var(--ink-3);
}
.jd-cta {
  width: 100%;
  margin-top: 10px;
}
.jd-empty {
  padding: 30px 0;
  text-align: center;
  font-size: 11px;
  color: var(--ink-3);
}

@media (max-width: 1080px) {
  .jobs-body {
    grid-template-columns: 1fr;
  }
  .job-detail {
    position: static;
    max-height: none;
  }
}
@media (max-width: 760px) {
  .ghead {
    flex-direction: column;
  }
  .table-head {
    display: none;
  }
  .jobrow {
    grid-template-columns: minmax(0, 1fr);
    gap: 4px;
  }
  .jr-match {
    text-align: left;
  }
}
</style>
