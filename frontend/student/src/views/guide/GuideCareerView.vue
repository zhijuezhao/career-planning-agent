<script setup lang="ts">
/**
 * 引导第 4 步：匹配策略 —— 主攻岗位确认
 * 契约（冻结）：
 * - 读 localStorage 'guide.matching_results' = [{ job_profile_id, match_score, analysis }]，1–3 项（后端最多给 3 条）
 * - 写 localStorage 'guide.selected_job' = { job_profile_id, title }，供第 5 步 GuideDoneView 读取
 * 缺失 / 解析失败 / 非数组 / 条数越界 → 提示并回退到选岗页，绝不渲染破损页面。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Refresh } from '@element-plus/icons-vue'
import RingGauge from '@/components/RingGauge.vue'
import { jobsApi, type JobProfileResponse } from '@/api/jobs'
import type { MatchAnalysis } from '@/api/matching'
import { useJourneyStore } from '@/stores/journey'

const MATCHING_KEY = 'guide.matching_results'
const SELECTED_KEY = 'guide.selected_job'

/** 仅取第 3 步契约保证存在的两个字段，结构上兼容多余键（analysis 等） */
interface MatchItem {
  job_profile_id: number
  match_score: number
  /** 逐维对比数据：第 3 步写入，缺失时本页降级为「暂无维度对比数据」 */
  analysis?: MatchAnalysis | null
}

interface DimensionRow {
  dimKey: string
  detail: {
    user_score: number
    job_score: number
    match_ratio: number
  }
}

const router = useRouter()
const journey = useJourneyStore()

const loading = ref(true)
const ready = ref(false)
const selectedId = ref<number | null>(null)
const matches = ref<MatchItem[]>([])
/** 详情逐个 try/catch，失败落 null，页面降级而不是空白 */
const details = ref<Record<number, JobProfileResponse | null>>({})

function isRecord(value: unknown): value is Record<string, any> {
  return typeof value === 'object' && value !== null
}

/** 读 + 校验选岗结果；任何异常都返回 null 交给调用方回退 */
function readMatchingResults(): MatchItem[] | null {
  try {
    const raw = localStorage.getItem(MATCHING_KEY)
    if (!raw) return null
    const parsed: unknown = JSON.parse(raw)
    // 后端 results 为 items[:3]，岗位不足时可能只有 1–2 条：只校验区间，不要求恰 3
    if (!Array.isArray(parsed) || parsed.length < 1 || parsed.length > 3) return null
    const items: MatchItem[] = []
    for (const row of parsed) {
      if (!isRecord(row)) return null
      const id = Number(row.job_profile_id)
      if (!Number.isFinite(id)) return null
      const score = Number(row.match_score)
      const analysis = isRecord(row.analysis) ? (row.analysis as MatchAnalysis) : null
      items.push({
        job_profile_id: id,
        match_score: Number.isFinite(score) ? score : 0,
        analysis,
      })
    }
    return items
  } catch {
    return null
  }
}

function titleOf(jobProfileId: number): string {
  return details.value[jobProfileId]?.title ?? `岗位 #${jobProfileId}`
}

/** 唯一的写入口：选择变化与默认选中/详情补全后都调用它 */
function persistSelection() {
  const id = selectedId.value
  if (id == null) return
  const title = details.value[id]?.title ?? ''
  try {
    localStorage.setItem(SELECTED_KEY, JSON.stringify({ job_profile_id: id, title }))
  } catch {
    /* localStorage 不可用时忽略，不阻塞交互 */
  }
}

function selectJob(jobProfileId: number) {
  if (selectedId.value === jobProfileId) return
  selectedId.value = jobProfileId
  persistSelection()
}

/** 单选语义 + 键盘可达性 */
function onCardKeydown(event: KeyboardEvent, jobProfileId: number) {
  if (event.key === 'Enter' || event.key === ' ' || event.key === 'Spacebar') {
    event.preventDefault()
    selectJob(jobProfileId)
  }
}

async function loadDetails(items: MatchItem[]): Promise<void> {
  const map: Record<number, JobProfileResponse | null> = {}
  await Promise.all(
    items.map(async (item) => {
      try {
        map[item.job_profile_id] = await jobsApi.getDetail(item.job_profile_id)
      } catch {
        map[item.job_profile_id] = null   // 单个岗位详情失败 → 降级展示，不影响整页
      }
    }),
  )
  details.value = map
}

async function bootstrap(): Promise<void> {
  loading.value = true
  const items = readMatchingResults()
  if (!items) {
    loading.value = false
    ElMessage.warning('匹配数据缺失，请重新选岗')
    await router.replace('/guide/match')
    return
  }
  matches.value = items
  // 默认选中第一项（重进本页时保留用户已有的选择）
  selectedId.value = readExistingSelection() ?? items[0].job_profile_id
  persistSelection()                       // 立即写入，避免首次「下一步」时 key 尚不存在
  try {
    await loadDetails(items)
  } catch {
    details.value = {}                     // 兜底：详情整体异常也保留列表
  }
  persistSelection()                       // 详情到位后补全 title
  ready.value = true
  loading.value = false
}

/** 已存在的 guide.selected_job 只在仍属于本次匹配结果时复用 */
function readExistingSelection(): number | null {
  try {
    const raw = localStorage.getItem(SELECTED_KEY)
    if (!raw) return null
    const parsed: unknown = JSON.parse(raw)
    if (!isRecord(parsed)) return null
    const id = Number(parsed.job_profile_id)
    if (!Number.isFinite(id)) return null
    return matches.value.some(m => m.job_profile_id === id) ? id : null
  } catch {
    return null
  }
}

onMounted(() => { void bootstrap() })

function scorePercent(matchScore: number): number {
  return Math.round((Number.isFinite(matchScore) ? matchScore : 0) * 100)
}

/** 逐维对比：analysis 可能整体缺失 → 全部走可选链 */
function dimensionRows(item: MatchItem): DimensionRow[] {
  const dimensionMatches = item.analysis?.dimension_matches
  if (!isRecord(dimensionMatches)) return []
  const rows: DimensionRow[] = []
  for (const [dimKey, raw] of Object.entries(dimensionMatches)) {
    const detail: Record<string, any> = isRecord(raw) ? raw : {}
    rows.push({
      dimKey,
      detail: {
        user_score: Number(detail.user_score) || 0,
        job_score: Number(detail.job_score) || 0,
        match_ratio: Number(detail.match_ratio) || 0,
      },
    })
  }
  return rows
}

function confirmStrategy(): void {
  if (selectedId.value == null) return
  persistSelection()
  journey.setGuideStep('done')
  void router.push('/guide/done')
}

function goBack(): void {
  void router.push('/guide/match')
}

/** 主攻岗的六维差距：gap = user - job（统一到 0~1），按「差距最大」优先排序 */
const gapRows = computed(() => {
  const item = matches.value.find(m => m.job_profile_id === selectedId.value) ?? matches.value[0]
  const dimensionMatches = item?.analysis?.dimension_matches
  if (!dimensionMatches) return []
  return Object.entries(dimensionMatches)
    .map(([name, raw]) => {
      const detail = (raw ?? {}) as unknown as Record<string, unknown>
      const rawUser = Number(detail.user_score) || 0
      const rawJob = Number(detail.job_score) || 0
      // 后端维度分可能是 0~1 比例，也可能是 0~10（十分制）；用较大值判量纲后统一到 0~1
      const scale = Math.max(rawUser, rawJob) > 1 ? 10 : 1
      const user = rawUser / scale
      const job = rawJob / scale
      return { name, user, job, gap: user - job }
    })
    .sort((a, b) => a.gap - b.gap)
})

const selectedTitle = computed(() => {
  if (selectedId.value == null) return ''
  return titleOf(selectedId.value)
})

function pct(value: number): string {
  return `${Math.round((Number.isFinite(value) ? value : 0) * 100)}%`
}
</script>

<template>
  <div class="guide-page">
    <header class="ghead">
      <div>
        <span class="u-kicker">STEP 04 / STRATEGY</span>
        <h2 class="u-h1 gtitle">匹配策略</h2>
        <p class="gdesc">
          从匹配结果里选 1 个主攻方向；右侧按六维差距从大到小排序，报告会围绕它展开。
        </p>
      </div>
      <button type="button" class="u-btn u-btn--sec u-btn--sm" @click="goBack">上一步</button>
    </header>

    <div v-if="loading" class="state-box">
      <el-icon class="is-loading" :size="24"><Refresh /></el-icon>
      <p class="state-text">正在加载匹配结果…</p>
    </div>

    <template v-else-if="ready">
      <div class="career-grid">
        <section class="u-card pick-card">
          <div class="card-head">
            <h3 class="u-h3">选择主攻岗位</h3>
            <span class="u-tag u-tag--muted">单选</span>
          </div>

          <div class="pick-list" role="radiogroup" aria-label="主攻岗位">
            <div
              v-for="m in matches"
              :key="m.job_profile_id"
              class="pick-item"
              :class="{ 'is-selected': selectedId === m.job_profile_id }"
              role="radio"
              :aria-checked="selectedId === m.job_profile_id"
              :tabindex="selectedId === m.job_profile_id ? 0 : -1"
              @click="selectJob(m.job_profile_id)"
              @keydown="onCardKeydown($event, m.job_profile_id)"
            >
              <span class="pick-radio" aria-hidden="true"><i v-if="selectedId === m.job_profile_id" /></span>
              <div class="pick-main">
                <div class="pick-head">
                  <h4>{{ titleOf(m.job_profile_id) }}</h4>
                  <RingGauge :value="scorePercent(m.match_score)" :size="54" label="匹配" unit="%" />
                </div>
                <p class="pick-meta">
                  <template v-if="details[m.job_profile_id]">
                    {{ details[m.job_profile_id]?.industry || '行业未标注' }}
                    · {{ details[m.job_profile_id]?.level || '等级未标注' }}
                    · {{ details[m.job_profile_id]?.salary_range || '薪资面议' }}
                  </template>
                  <template v-else>岗位详情暂时不可用</template>
                </p>
                <p v-if="details[m.job_profile_id]?.summary" class="pick-summary">
                  {{ details[m.job_profile_id]?.summary }}
                </p>
                <p v-if="!dimensionRows(m).length" class="pick-empty">该岗位暂无维度对比数据</p>
              </div>
            </div>
          </div>
        </section>

        <section class="u-card u-card-pad gap-card">
          <div class="card-head">
            <h3 class="u-h3">六维差距排序</h3>
            <span v-if="selectedTitle" class="u-tag u-tag--acc">{{ selectedTitle }}</span>
          </div>
          <p class="gap-note">按「差距最大」优先排序，不做乐观估算。</p>

          <div v-if="gapRows.length" class="gap-list">
            <div v-for="row in gapRows" :key="row.name" class="gap-row">
              <div class="gap-top">
                <b>{{ row.name }}</b>
                <span class="u-tag" :class="row.gap >= 0 ? 'u-tag--ok' : 'u-tag--warn'">
                  {{ row.gap >= 0 ? '达标' : `差 ${pct(Math.abs(row.gap))}` }}
                </span>
                <span class="gap-values u-num">{{ pct(row.user) }} / {{ pct(row.job) }}</span>
              </div>
              <div class="gap-bars" aria-hidden="true">
                <i class="gap-user" :style="{ width: pct(row.user) }" />
                <i class="gap-job" :style="{ left: pct(row.job) }" />
              </div>
            </div>
          </div>
          <p v-else class="gap-empty">该岗位暂无维度对比数据，无法排序。</p>

          <p class="gap-foot">具体的每周补强动作由报告生成；这里只给差距与顺序，不编造计划。</p>
        </section>
      </div>

      <div class="confirm-bar">
        <p class="confirm-hint">
          {{ selectedTitle ? `主攻方向：${selectedTitle}` : '请选择一个岗位作为主攻方向' }}
        </p>
        <el-button
          type="primary"
          class="confirm-btn"
          :disabled="selectedId == null"
          @click="confirmStrategy"
        >
          确定策略，生成报告
        </el-button>
      </div>
    </template>
  </div>
</template>

<style scoped>
.guide-page {
  display: flex;
  flex-direction: column;
  gap: var(--space-5);
}
.page-head {
  text-align: center;
}
.guide-title {
  font-family: var(--font-display);
  font-size: 28px;
  font-weight: 600;
  color: var(--c-text-1);
  margin: 0 0 var(--space-3);
}
.guide-desc {
  font-size: 15px;
  color: var(--c-text-2);
  margin: 0;
  line-height: 1.6;
}

/* 状态区 */
.state-box {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--space-3);
  min-height: 200px;
  background: var(--c-surface);
  border: 1px solid var(--c-bg-mute);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-xs);
  color: var(--c-text-3);
}
.state-text {
  font-size: var(--text-sm);
  margin: 0;
}

/* 岗位对比列表 */
.job-list {
  display: flex;
  flex-direction: column;
}
.job-card {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding: var(--space-5);
  cursor: pointer;
  background: var(--c-surface);
  border: 1px solid transparent;
  border-bottom-color: var(--c-bg-mute);
  transition: background-color 0.2s ease, border-color 0.2s ease, box-shadow 0.2s ease;
}
.job-card:last-child {
  border-bottom-color: transparent;
}
.job-card:hover {
  background: var(--c-bg-soft);
}
.job-card.is-checked {
  background: var(--c-brand-lighter);
  border-color: var(--c-brand);
  box-shadow: var(--shadow-sm);
}
.job-card:focus-visible {
  outline: none;
  border-color: var(--c-brand);
}
.job-head {
  display: flex;
  align-items: center;
  gap: var(--space-3);
}
.job-check {
  flex-shrink: 0;
}
.job-title {
  flex: 1;
  min-width: 0;
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  color: var(--c-text-1);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.job-summary {
  margin: 0;
  font-size: var(--text-sm);
  color: var(--c-text-2);
  line-height: 1.6;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.job-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-2) var(--space-3);
}
.meta-item {
  font-size: var(--text-xs);
  color: var(--c-text-3);
  background: var(--c-bg-soft);
  border: 1px solid var(--c-bg-mute);
  border-radius: var(--radius-full);
  padding: 2px var(--space-2);
}
.job-card.is-checked .meta-item {
  background: var(--c-surface);
}
.job-dims {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}
.dim-row {
  display: flex;
  align-items: center;
  gap: var(--space-2);
}
.dim-row :deep(.dimension-bar) {
  flex: 1;
  min-width: 0;
}
.dim-ratio {
  flex-shrink: 0;
  width: 40px;
  text-align: right;
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--c-text-2);
}
.job-dims-empty {
  margin: 0;
  font-size: var(--text-xs);
  color: var(--c-text-3);
}

/* 确认区 */
.confirm-bar {
  display: flex;
  justify-content: center;
  padding: var(--space-2) 0 var(--space-4);
}
.confirm-btn {
  min-width: 220px;
  border-radius: var(--radius-full);
  font-weight: 600;
}

@media (max-width: 768px) {
  .guide-title {
    font-size: 22px;
  }
  .job-card {
    padding: var(--space-4);
  }
}
/* ── S6：两栏（主攻岗 + 差距排序） ── */
.guide-page {
  padding-bottom: 76px;
}
.ghead {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  text-align: left;
}
.gtitle {
  margin: 10px 0 0;
}
.gdesc {
  margin: 10px 0 0;
  max-width: 560px;
  font-size: 13px;
  line-height: 1.9;
  color: var(--ink-2);
}
.career-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.15fr) minmax(0, 0.85fr);
  gap: 16px;
  align-items: start;
}
.pick-card {
  padding: 16px;
}
.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}
.card-head h3 {
  margin: 0;
}
.pick-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.pick-item {
  display: flex;
  gap: 10px;
  padding: 12px;
  border: 1px solid var(--line-2);
  border-radius: var(--r-sm);
  background: var(--surface);
  cursor: pointer;
  transition: border-color 0.18s, background 0.18s, box-shadow 0.18s;
}
.pick-item:hover {
  border-color: rgba(37, 99, 235, 0.3);
}
.pick-item.is-selected {
  border-color: rgba(37, 99, 235, 0.5);
  background: var(--acc-soft);
  box-shadow: 0 8px 20px -18px rgba(37, 99, 235, 0.6);
}
.pick-radio {
  flex: none;
  width: 16px;
  height: 16px;
  margin-top: 3px;
  border-radius: 50%;
  border: 1.5px solid var(--line);
  background: var(--surface);
  display: inline-flex;
  align-items: center;
  justify-content: center;
}
.pick-item.is-selected .pick-radio {
  border-color: var(--acc);
}
.pick-radio i {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--acc);
}
.pick-main {
  flex: 1;
  min-width: 0;
}
.pick-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}
.pick-head h4 {
  margin: 0;
  font-size: 14px;
  font-weight: 700;
  letter-spacing: -0.02em;
  color: var(--ink);
}
.pick-meta {
  margin: 4px 0 0;
  font-size: 10.5px;
  color: var(--ink-3);
}
.pick-summary {
  margin: 8px 0 0;
  font-size: 11px;
  line-height: 1.8;
  color: var(--ink-2);
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.pick-empty {
  margin: 8px 0 0;
  font-size: 10.5px;
  color: var(--warn);
}

/* 差距排序 */
.gap-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.gap-note {
  margin: 0;
  font-size: 10.5px;
  color: var(--ink-3);
}
.gap-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
  margin-top: 4px;
}
.gap-row {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.gap-top {
  display: flex;
  align-items: center;
  gap: 8px;
}
.gap-top b {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--ink);
}
.gap-values {
  margin-left: auto;
  font-size: 10.5px;
  color: var(--ink-3);
}
.gap-bars {
  position: relative;
  height: 6px;
  border-radius: 3px;
  background: var(--line-2);
  overflow: hidden;
}
.gap-user {
  position: absolute;
  left: 0;
  top: 0;
  height: 100%;
  border-radius: 3px;
  background: linear-gradient(90deg, var(--acc), var(--acc-fill));
}
.gap-job {
  position: absolute;
  top: -2px;
  width: 2px;
  height: 10px;
  background: #64748b;
}
.gap-empty {
  margin: 8px 0 0;
  font-size: 11px;
  color: var(--ink-3);
}
.gap-foot {
  margin: auto 0 0;
  padding-top: 10px;
  border-top: 1px solid var(--line-2);
  font-size: 10.5px;
  line-height: 1.7;
  color: var(--ink-3);
}

/* 吸底确认 */
.confirm-bar {
  position: sticky;
  bottom: 0;
  z-index: 10;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 14px 18px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: rgba(255, 255, 255, 0.9);
  backdrop-filter: blur(10px);
  box-shadow: 0 -14px 28px -24px rgba(16, 24, 40, 0.35);
}
.confirm-hint {
  margin: 0;
  font-size: 11px;
  color: var(--ink-3);
}
.confirm-btn {
  flex: none;
  border-radius: var(--r-sm);
  font-weight: 600;
}

@media (max-width: 1080px) {
  .career-grid {
    grid-template-columns: 1fr;
  }
}
@media (max-width: 760px) {
  .ghead,
  .confirm-bar {
    flex-direction: column;
    align-items: stretch;
  }
}
</style>
