<script setup lang="ts">
/**
 * 业务区总览（S7）
 * 数据源：/reports/records、/profile/snapshots(+detail)、/journey/status、/resume/latest + portrait-gaps、/jobs(limit=1 取 total)
 * KPI 全部真实：画像完整度、快照数、报告版本、待补维度。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import {
  Document,
  Files,
  Notebook,
  WarningFilled,
  Warning,
  Refresh,
  ArrowRight,
} from '@element-plus/icons-vue'
import DashboardStatCard from '@/components/DashboardStatCard.vue'
import SectionCard from '@/components/SectionCard.vue'
import EmptyState from '@/components/EmptyState.vue'
import RadarChart from '@/components/RadarChart.vue'
import { reportApi, type ReportRecord } from '@/api/report'
import { profileApi, type SnapshotSummary, type SnapshotDetail, type EvidenceItem } from '@/api/profile'
import { jobsApi } from '@/api/jobs'
import { matchingApi, type MatchRecordItem } from '@/api/matching'
import { useJourneyStore } from '@/stores/journey'

/** 五层键：用于估算画像完成度 */
const LAYER_KEYS = ['intention', 'traits', 'practice', 'soft_skills', 'hard_skills'] as const
const REPORT_SNIPPET_MAX = 300
const MAX_TIMELINE = 6

const router = useRouter()
const journey = useJourneyStore()

const loading = ref(true)
const error = ref('')
const partialError = ref('')
const records = ref<ReportRecord[]>([])
const snapshots = ref<SnapshotSummary[]>([])
const latestText = ref('')
const snippetLoading = ref(false)
const snippetError = ref('')
const jobsTotal = ref<number | null>(null)
/** 待补维度数（来自 portrait-gaps）；null = 没有简历/接口不可用，不显示 0 */
const missingDims = ref<number | null>(null)
/** 最近一次匹配的前 3 名（来自落库明细，S10 新增只读接口） */
const matchRecords = ref<MatchRecordItem[]>([])
const matchSnapshot = ref<number | null>(null)

interface LayerCount {
  filled: number
  total: number
}
const layerCount = ref<LayerCount | null>(null)

/** 最新快照的六维分（扁平 {维度: 分}）与证据池 */
const dimScores = ref<Record<string, number>>({})
const evidencePool = ref<EvidenceItem[]>([])
const dimMeta = ref<Record<string, { refs: string[]; snippet: string; reason: string }>>({})
const activeDim = ref<string | null>(null)

let loadSeq = 0

function formatDateTime(value: string | null | undefined): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return String(value)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

function shortSerial(serial: string | null | undefined): string {
  return serial ? String(serial).slice(0, 8) : '—'
}

function isLayerFilled(value: unknown): boolean {
  if (value == null) return false
  if (typeof value === 'string') return value.trim().length > 0
  if (Array.isArray(value)) return value.length > 0
  if (typeof value === 'object') {
    return Object.values(value as Record<string, unknown>).some(v => isLayerFilled(v))
  }
  return true
}

function countLayers(detail: SnapshotDetail): LayerCount {
  const layers = detail.five_layers ?? {}
  const filled = LAYER_KEYS.filter(k => isLayerFilled(layers[k])).length
  return { filled, total: LAYER_KEYS.length }
}

const completeness = computed<number | null>(() => {
  if (!layerCount.value) return null
  return Math.round((layerCount.value.filled / layerCount.value.total) * 100)
})

const reportVersionCount = computed(() => journey.reportVersions || records.value.length)
const snapshotCount = computed(() => snapshots.value.length)
const latestRecord = computed<ReportRecord | null>(() => records.value[0] ?? null)

/* ---------------- 能力看板 ---------------- */

interface DimRow {
  name: string
  score: number | null
  scoreText: string
  evidenceCount: number
  snippet: string
}

const dimRows = computed<DimRow[]>(() =>
  Object.entries(dimScores.value).map(([name, value]) => {
    const meta = dimMeta.value[name]
    const score = Number.isFinite(Number(value)) ? Number(value) : null
    return {
      name,
      score,
      scoreText: score == null ? '缺维' : String(score),
      evidenceCount: meta?.refs.length ?? 0,
      snippet: meta?.snippet ?? '',
    }
  }),
)

const radarData = computed(() => {
  const rows = dimRows.value.filter(row => row.score != null)
  if (!rows.length) return null
  return {
    indicators: rows.map(row => ({ name: row.name, max: 10 })),
    values: rows.map(row => Number(row.score)),
    total_score: null,
  }
})

const activeRow = computed<DimRow | null>(() => {
  const rows = dimRows.value
  if (!rows.length) return null
  return rows.find(row => row.name === activeDim.value) ?? rows[0]
})

const evidenceCoverage = computed(() => evidencePool.value.length)

/* ---------------- 动态时间线 ---------------- */

interface TimelineEvent {
  key: string
  kind: 'snapshot' | 'report'
  title: string
  time: string
}

const timeline = computed<TimelineEvent[]>(() => {
  const events: TimelineEvent[] = [
    ...snapshots.value.map(s => ({
      key: `s-${s.id}`,
      kind: 'snapshot' as const,
      title: `画像快照已冻结 · ${shortSerial(s.serial_no)}`,
      time: s.created_at,
    })),
    ...records.value.map(r => ({
      key: `r-${r.id}`,
      kind: 'report' as const,
      title: `生成第 ${r.version} 版职业报告`,
      time: r.created_at,
    })),
  ]
  return events
    .sort((a, b) => new Date(b.time).getTime() - new Date(a.time).getTime())
    .slice(0, MAX_TIMELINE)
})

/* ---------------- 加载 ---------------- */

/** 片段预览：去掉 Markdown 记号，避免正文里露出 `##` / `**` */
function previewText(text: string): string {
  return text
    .replace(/^#{1,6}\s*/gm, '')
    .replace(/\*\*/g, '')
    .replace(/^[-*]\s+/gm, '· ')
    .replace(/`/g, '')
    .replace(/\n{3,}/g, '\n\n')
    .slice(0, REPORT_SNIPPET_MAX)
}

async function loadSnippet(seq = loadSeq): Promise<void> {
  const latest = latestRecord.value
  if (!latest) {
    latestText.value = ''
    snippetError.value = ''
    return
  }
  snippetLoading.value = true
  snippetError.value = ''
  try {
    const detail = await reportApi.getRecord(latest.id)
    if (seq !== loadSeq) return
    const text = (detail.report_text || '').trim()
    latestText.value = previewText(text)
    if (!latestText.value) snippetError.value = '报告正文为空'
  } catch {
    if (seq !== loadSeq) return
    latestText.value = ''
    snippetError.value = '报告正文加载失败'
  } finally {
    if (seq === loadSeq) snippetLoading.value = false
  }
}

function retrySnippet(): void {
  void loadSnippet()
}

function applySnapshotDetail(detail: SnapshotDetail): void {
  layerCount.value = countLayers(detail)
  const rawScores = (detail.dimension_scores ?? {}) as Record<string, unknown>
  const scores: Record<string, number> = {}
  for (const [name, value] of Object.entries(rawScores)) {
    const num = Number(value)
    if (Number.isFinite(num)) scores[name] = num
  }
  dimScores.value = scores
  evidencePool.value = Array.isArray(detail.evidence_pool) ? detail.evidence_pool : []

  // 逐维证据引用在 form.dimension_scoring.dimensions 里（旧快照可能没有）
  const scoring = (detail.form?.dimension_scoring ?? {}) as {
    dimensions?: Record<string, { evidence_refs?: string[]; snippet?: string | null; reason?: string | null } | null>
  }
  const meta: Record<string, { refs: string[]; snippet: string; reason: string }> = {}
  for (const [name, dim] of Object.entries(scoring.dimensions ?? {})) {
    meta[name] = {
      refs: Array.isArray(dim?.evidence_refs) ? dim!.evidence_refs! : [],
      snippet: (dim?.snippet ?? '').trim(),
      reason: (dim?.reason ?? '').trim(),
    }
  }
  dimMeta.value = meta
  if (!activeDim.value || !(activeDim.value in scores)) {
    activeDim.value = Object.keys(scores)[0] ?? null
  }
}

async function loadDashboard(): Promise<void> {
  const seq = ++loadSeq
  loading.value = true
  error.value = ''
  partialError.value = ''
  snippetError.value = ''

  try {
    const [recRes, snapRes] = await Promise.allSettled([
      reportApi.getRecords(),
      profileApi.getSnapshots(),
    ])
    if (seq !== loadSeq) return
    records.value = recRes.status === 'fulfilled' ? recRes.value : []
    snapshots.value = snapRes.status === 'fulfilled' ? snapRes.value : []
    if (recRes.status === 'rejected' && snapRes.status === 'rejected') {
      error.value = '总览数据加载失败，请稍后重试'
    } else if (recRes.status === 'rejected') {
      partialError.value = '报告列表加载失败，报告相关统计可能不准'
    } else if (snapRes.status === 'rejected') {
      partialError.value = '画像快照列表加载失败，画像相关统计可能不准'
    }

    try {
      await journey.fetchStatus()
    } catch {
      /* 离线等场景忽略 */
    }
    if (seq !== loadSeq) return

    // 快照详情 / 报告正文 / 岗位总数 / 待补维度：互不依赖，并行拉
    const latestSnap = snapshots.value[0]
    const detailTask = latestSnap
      ? profileApi.getSnapshotDetail(latestSnap.id).then(d => {
          if (seq === loadSeq) applySnapshotDetail(d)
        }).catch(() => {
          if (seq === loadSeq) layerCount.value = null
        })
      : Promise.resolve()

    const jobsTask = jobsApi.getList({ limit: 1 }).then(r => {
      if (seq === loadSeq) jobsTotal.value = r.total
    }).catch(() => {
      if (seq === loadSeq) jobsTotal.value = null
    })

    const matchTask = (async () => {
      const snapshotId = journey.snapshotId
      if (snapshotId == null) return
      if (seq === loadSeq) matchSnapshot.value = snapshotId
      try {
        const res = await matchingApi.getRecords(snapshotId)
        if (seq !== loadSeq) return
        matchRecords.value = res.items
          .filter(item => item.status === 'success' && item.score != null)
          .slice(0, 3)
      } catch {
        if (seq === loadSeq) matchRecords.value = []
      }
    })()

    const gapsTask = profileApi.getLatestResume()
      .then(latest => profileApi.getPortraitGaps(latest.resume_id))
      .then(gaps => {
        if (seq === loadSeq) missingDims.value = gaps.missing.length
      })
      .catch(() => {
        if (seq === loadSeq) missingDims.value = null
      })

    await Promise.all([detailTask, jobsTask, gapsTask, matchTask, loadSnippet(seq)])
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

onMounted(() => { void loadDashboard() })

function reload(): void {
  if (loading.value) return
  void loadDashboard()
}

function goAllReports(): void {
  router.push('/career')
}

function goToGuide(): void {
  journey.setGuideStep('resume')
  router.push('/guide/resume')
}

function selectDim(name: string): void {
  activeDim.value = name
}
</script>

<template>
  <div class="dashboard">
    <header class="dash-head">
      <div>
        <span class="u-kicker">BUSINESS HALL</span>
        <h2 class="u-h1 dash-title">业务大厅</h2>
        <p class="dash-desc">你的画像、匹配与报告一览。</p>
      </div>
      <div class="dash-actions">
        <button type="button" class="u-btn u-btn--sec u-btn--sm" @click="reload">
          <el-icon><Refresh /></el-icon>刷新
        </button>
        <button type="button" class="u-btn u-btn--pri u-btn--sm" @click="goToGuide">重新引导</button>
      </div>
    </header>

    <div v-if="loading" class="state-box">
      <el-icon class="is-loading" :size="24"><Refresh /></el-icon>
      <p class="state-text">正在加载总览数据…</p>
    </div>

    <template v-else>
      <p v-if="error" class="error-note">
        <el-icon><WarningFilled /></el-icon>
        <span>{{ error }}</span>
      </p>
      <p v-else-if="partialError" class="error-note error-note--soft">
        <el-icon><WarningFilled /></el-icon>
        <span>{{ partialError }}</span>
      </p>

      <div class="stat-grid">
        <DashboardStatCard
          label="画像完整度"
          :value="completeness == null ? '—' : completeness"
          :suffix="completeness == null ? '' : '%'"
          :icon="Document"
          :hint="layerCount ? `五层画像已填 ${layerCount.filled}/${layerCount.total} 层` : '暂无画像快照'"
          :muted="completeness == null"
        />
        <DashboardStatCard
          label="画像快照"
          :value="snapshotCount"
          suffix="个"
          :icon="Files"
          hint="每次冻结一份快照"
        />
        <DashboardStatCard
          label="报告版本"
          :value="reportVersionCount"
          suffix="版"
          :icon="Notebook"
          hint="生成报告新增一个版本"
        />
        <DashboardStatCard
          label="待补维度"
          :value="missingDims == null ? '—' : missingDims"
          :suffix="missingDims == null ? '' : '个'"
          :icon="Warning"
          :hint="missingDims == null ? '暂无简历或接口不可用' : (missingDims ? '补齐后匹配更准' : '六维证据齐全')"
          :muted="missingDims == null"
        />
      </div>

      <div class="dash-body">
        <div class="dash-main">
          <SectionCard
            title="最新报告"
            :subtitle="latestRecord ? `第 ${latestRecord.version} 版 · ${formatDateTime(latestRecord.created_at)}` : ''"
          >
            <template #header>
              <el-button v-if="latestRecord" link type="primary" @click="goAllReports">
                查看全部 →
              </el-button>
            </template>

            <div v-if="snippetLoading" class="snippet-loading">正在读取报告正文…</div>
            <p v-else-if="latestText" class="report-snippet">{{ latestText }}…</p>
            <div v-else-if="snippetError" class="snippet-error">
              <p class="snippet-error-text">{{ snippetError }}</p>
              <el-button link type="primary" @click="retrySnippet">重试</el-button>
            </div>
            <EmptyState
              v-else
              title="还没有报告"
              description="完成画像确认与岗位匹配后即可生成第一份职业规划报告。"
            />
          </SectionCard>

          <SectionCard
            :title="matchRecords.length ? '推荐岗位' : '岗位库'"
            :subtitle="jobsTotal == null ? '' : `共 ${jobsTotal} 个岗位`"
          >
            <template #header>
              <el-button link type="primary" @click="router.push('/jobs')">全部岗位 →</el-button>
            </template>

            <ul v-if="matchRecords.length" class="rec-list">
              <li v-for="rec in matchRecords" :key="rec.job_profile_id">
                <span class="rec-rank u-num">{{ String(rec.rank).padStart(2, '0') }}</span>
                <span class="rec-title">{{ rec.job_title || `岗位 #${rec.job_profile_id}` }}</span>
                <b class="rec-score u-num">{{ Math.round((rec.score ?? 0) * 100) }}%</b>
              </li>
            </ul>
            <p v-if="matchRecords.length" class="jobs-hint">
              来自快照 #{{ matchSnapshot }} 的最近一次匹配；逐维对标在岗位库右栏查看。
            </p>

            <div v-else-if="jobsTotal != null" class="jobs-teaser">
              <p class="jobs-hint">还没有匹配记录。去岗位库或重新走一遍引导，完成后这里会显示推荐岗位。</p>
            </div>
            <p v-else class="jobs-hint">岗位库暂时不可用。</p>
          </SectionCard>
        </div>

        <aside class="dash-side">
          <section class="u-card u-card-pad board-card">
            <div class="card-head">
              <h3 class="u-h3">能力看板</h3>
              <span class="u-tiny">点维度看证据</span>
            </div>

            <RadarChart :data="radarData" height="210px" />

            <ul v-if="dimRows.length" class="board-list">
              <li
                v-for="row in dimRows"
                :key="row.name"
                class="board-row"
                :class="{ 'is-active': row.name === activeRow?.name, 'is-null': row.score == null }"
              >
                <button type="button" @click="selectDim(row.name)">
                  <span class="board-name">{{ row.name }}</span>
                  <div class="board-bar">
                    <i :style="{ width: `${Math.min(100, (row.score ?? 0) * 10)}%` }" />
                  </div>
                  <b class="u-num">{{ row.scoreText }}</b>
                </button>
              </li>
            </ul>
            <p v-else class="board-empty">还没有六维评分数据。</p>

            <div v-if="activeRow" class="board-dossier">
              <p class="board-dossier-title">
                {{ activeRow.name }} · 证据 {{ activeRow.evidenceCount }} 条
              </p>
              <p v-if="activeRow.snippet" class="board-dossier-line">摘句：{{ activeRow.snippet }}</p>
              <p v-else class="board-dossier-line is-muted">该维没有可展示的摘句（旧快照可能没有证据链）。</p>
              <p class="board-dossier-meta">
                证据覆盖：快照内共 {{ evidenceCoverage }} 条
              </p>
            </div>
          </section>

          <section class="u-card u-card-pad timeline-card">
            <div class="card-head">
              <h3 class="u-h3">动态</h3>
              <span class="u-tiny">最近 {{ timeline.length }} 条</span>
            </div>
            <ul v-if="timeline.length" class="timeline">
              <li v-for="(event, index) in timeline" :key="event.key" class="tl-item">
                <span class="tl-line" :class="{ 'is-last': index === timeline.length - 1 }" aria-hidden="true">
                  <b />
                  <i v-if="index < timeline.length - 1" />
                </span>
                <div class="tl-main">
                  <b>{{ event.title }}</b>
                  <span>{{ formatDateTime(event.time) }}</span>
                </div>
                <span class="u-tag" :class="event.kind === 'report' ? 'u-tag--acc' : ''">
                  {{ event.kind === 'report' ? '报告' : '快照' }}
                </span>
              </li>
            </ul>
            <p v-else class="board-empty">还没有快照或报告记录。</p>
          </section>

          <button type="button" class="side-link" @click="goAllReports">
            查看全部报告
            <el-icon><ArrowRight /></el-icon>
          </button>
        </aside>
      </div>
    </template>
  </div>
</template>

<style scoped>
.dashboard {
  display: flex;
  flex-direction: column;
  gap: 18px;
}
.dash-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}
.dash-title {
  margin: 8px 0 0;
}
.dash-desc {
  margin: 8px 0 0;
  font-size: 13px;
  color: var(--ink-2);
}
.dash-actions {
  display: flex;
  gap: 8px;
}
.state-box {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 12px;
  min-height: 240px;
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
.error-note--soft {
  color: var(--warn);
}

/* KPI */
.stat-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}

/* 两栏 */
.dash-body {
  display: grid;
  grid-template-columns: minmax(0, 1.55fr) minmax(0, 0.85fr);
  gap: 14px;
  align-items: start;
}
.dash-main,
.dash-side {
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-width: 0;
}

/* 报告片段 */
.snippet-loading {
  font-size: 12px;
  color: var(--ink-3);
}
.report-snippet {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.9;
  color: var(--ink-2);
  white-space: pre-wrap;
  word-break: break-word;
}
.snippet-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 14px;
  border: 1px dashed var(--line);
  border-radius: var(--r-sm);
}
.snippet-error-text {
  margin: 0;
  font-size: 12px;
  color: var(--ink-3);
}

/* 推荐岗位 */
.rec-list {
  list-style: none;
  margin: 0;
  padding: 0;
}
.rec-list li {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 0;
  border-bottom: 1px solid var(--line-2);
}
.rec-list li:last-child {
  border-bottom: none;
}
.rec-rank {
  flex: none;
  font-size: 10px;
  color: var(--acc);
}
.rec-title {
  flex: 1;
  min-width: 0;
  font-size: 12px;
  font-weight: 600;
  color: var(--ink);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.rec-score {
  font-size: 12px;
  font-weight: 600;
  color: var(--acc);
}
.jobs-teaser {
  display: flex;
  align-items: center;
  gap: 14px;
}
.jobs-count {
  margin: 0;
  font-size: 30px;
  font-weight: 600;
  letter-spacing: -0.03em;
  color: var(--ink);
}
.jobs-hint {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.8;
  color: var(--ink-3);
}

/* 能力看板 */
.board-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.card-head h3 {
  margin: 0;
}
.board-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.board-row button {
  width: 100%;
  display: grid;
  grid-template-columns: 68px 1fr 34px;
  align-items: center;
  gap: 8px;
  padding: 5px 7px;
  border: 0;
  border-radius: var(--r-xs);
  background: transparent;
  font-family: inherit;
  font-size: 10.5px;
  color: var(--ink-2);
  cursor: pointer;
  text-align: left;
}
.board-row button:hover {
  background: var(--surface-3);
}
.board-row.is-active button {
  background: var(--acc-soft);
}
.board-name {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.board-bar {
  height: 4px;
  border-radius: 2px;
  background: var(--line-2);
  overflow: hidden;
}
.board-bar i {
  display: block;
  height: 100%;
  border-radius: 2px;
  background: linear-gradient(90deg, var(--acc), var(--acc-fill));
}
.board-row.is-null .board-bar i {
  background: var(--line);
}
.board-row b {
  text-align: right;
  font-size: 10px;
  font-weight: 600;
  color: var(--ink);
}
.board-row.is-null b {
  color: var(--ink-3);
  font-family: inherit;
}
.board-empty {
  margin: 0;
  font-size: 11px;
  color: var(--ink-3);
}
.board-dossier {
  margin-top: 8px;
  padding-top: 10px;
  border-top: 1px solid var(--line-2);
}
.board-dossier-title {
  margin: 0;
  font-size: 11px;
  font-weight: 600;
  color: var(--ink);
}
.board-dossier-line {
  margin: 5px 0 0;
  font-size: 10.5px;
  line-height: 1.7;
  color: var(--ink-2);
}
.board-dossier-line.is-muted {
  color: var(--ink-3);
}
.board-dossier-meta {
  margin: 6px 0 0;
  font-size: 9.5px;
  color: var(--ink-3);
}

/* 动态时间线 */
.timeline-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.timeline {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
}
.tl-item {
  display: flex;
  gap: 9px;
  padding: 7px 0;
}
.tl-line {
  position: relative;
  flex: none;
  width: 10px;
  display: flex;
  flex-direction: column;
  align-items: center;
  padding-top: 4px;
}
.tl-line b {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--acc);
}
.tl-line i {
  flex: 1;
  width: 1px;
  margin-top: 3px;
  background: var(--line);
}
.tl-main {
  flex: 1;
  min-width: 0;
}
.tl-main b {
  display: block;
  font-size: 11px;
  font-weight: 600;
  color: var(--ink);
}
.tl-main span {
  display: block;
  margin-top: 2px;
  font-size: 9.5px;
  color: var(--ink-3);
}
.side-link {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  height: 34px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface);
  font-family: inherit;
  font-size: 11.5px;
  color: var(--ink-2);
  cursor: pointer;
}
.side-link:hover {
  color: var(--acc);
  border-color: rgba(37, 99, 235, 0.4);
}

@media (max-width: 1080px) {
  .stat-grid {
    grid-template-columns: 1fr 1fr;
  }
  .dash-body {
    grid-template-columns: 1fr;
  }
}
@media (max-width: 760px) {
  .dash-head {
    flex-direction: column;
  }
  .stat-grid {
    grid-template-columns: 1fr;
  }
}
</style>
