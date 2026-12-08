<script setup lang="ts">
/**
 * 引导第 2 步：画像解析结果确认
 * 左：五层能力画像（复用 PortraitFiveLayers）
 * 右：六维雷达 + 逐维证据链 + 完整度检查
 * 数据来源优先级：sessionStorage('guide.parse_result') → GET /resume/latest + /resume/{id}
 *
 * 口径红线：`score === null` 表示「该维没有可指认证据」，不是 0 分。
 * 雷达只画有证据的维度，缺维在图下单独标注。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Refresh, Search } from '@element-plus/icons-vue'
import RadarChart from '@/components/RadarChart.vue'
import PortraitFiveLayers from '@/components/PortraitFiveLayers.vue'
import EmptyState from '@/components/EmptyState.vue'
import {
  profileApi,
  type AbilityProfileData,
  type DimensionScoring,
  type EvidenceItem,
  type PortraitGaps,
  type RadarOption,
} from '@/api/profile'
import { useJourneyStore } from '@/stores/journey'

interface DimensionRow {
  name: string
  score: number | null
  status: string
  snippet: string
  reason: string
  evidence: EvidenceItem[]
}

const PARSE_RESULT_KEY = 'guide.parse_result'
const LAYER_KEYS = ['intention', 'traits', 'practice', 'soft_skills', 'hard_skills'] as const
const STATUS_LABEL: Record<string, string> = {
  ok: '正常',
  no_evidence: '无证据',
  failed: '打分失败',
  declared_absent: '已声明没有',
}

const router = useRouter()
const journey = useJourneyStore()

const loading = ref(true)
const confirming = ref(false)
/** 快照轮询的取消句柄：离开页面时中止，避免卸载后继续打 20 次请求 */
const snapshotAbort = ref<AbortController | null>(null)
const isEmpty = ref(false)
const fiveLayers = ref<AbilityProfileData | null>(null)
const scoring = ref<DimensionScoring | null>(null)
const radar = ref<RadarOption | null>(null)
const resumeId = ref<number | null>(null)
const rubricVersion = ref<string | null>(null)

/* ---------------- 五层 ---------------- */

function isFilled(value: unknown): boolean {
  if (value == null) return false
  if (typeof value === 'string') return value.trim().length > 0
  if (Array.isArray(value)) return value.length > 0
  if (typeof value === 'object') {
    return Object.values(value as Record<string, unknown>).some(item => isFilled(item))
  }
  return true
}

const hasPortrait = computed(() => {
  const layers = fiveLayers.value
  if (!layers) return false
  return LAYER_KEYS.some(key => isFilled((layers as Record<string, unknown>)[key]))
})

const filledLayerCount = computed(() => {
  const layers = fiveLayers.value
  if (!layers) return 0
  return LAYER_KEYS.filter(key => isFilled((layers as Record<string, unknown>)[key])).length
})

/* ---------------- 六维 ---------------- */

/** 缺维（score=null）不能画成 0：雷达只画有证据的维度，缺维单独标注 */
const missingDimNames = computed<string[]>(() => {
  const dims = scoring.value?.dimensions
  if (!dims) return []
  return Object.entries(dims)
    .filter(([, dim]) => dim?.score == null)
    .map(([name]) => name)
})

/** 用评分对象自行拼装雷达（null 维度剔除，不写 0） */
const radarFromScoring = computed<RadarOption | null>(() => {
  const dims = scoring.value?.dimensions
  if (!dims) return null
  const scored = Object.entries(dims)
    .filter(([, dim]) => dim?.score != null)
    .map(([name, dim]) => [name, Number(dim?.score)] as [string, number])
  if (scored.length === 0) return null
  const total = scoring.value?.total_dim_score
  return {
    indicators: scored.map(([name]) => ({ name, max: 10 })),
    values: scored.map(([, score]) => score),
    total_score: total == null ? null : Number(total),
  }
})

/** 优先用「剔除缺维」的自拼雷达；后端 radar 只在没有评分对象时兜底 */
const radarData = computed<RadarOption | null>(() => radarFromScoring.value ?? radar.value)

/* ---------------- 证据池（C 方案：分数可溯源） ---------------- */

const evidencePool = ref<EvidenceItem[]>([])
const expandedDims = ref<string[]>([])
const scoringMode = ref<string | null>(null)
/** 当前查看的维度（雷达点击 / 列表点击切换） */
const activeDim = ref<string | null>(null)

const evidenceById = computed(() => {
  const map: Record<string, EvidenceItem> = {}
  for (const item of evidencePool.value) {
    if (item?.id) map[item.id] = item
  }
  return map
})

/** 证据按 id 自然序（p2 在 p10 前、supp:* 在后）——与后端快照冻结顺序一致 */
function sortedEvidence(items: EvidenceItem[]): EvidenceItem[] {
  const key = (id: string): [number, number, string] => {
    const match = /^p(\d+)$/.exec(id)
    return match ? [0, Number(match[1]), ''] : [1, 0, id]
  }
  return [...items].sort((a, b) => {
    const ka = key(String(a.id ?? ''))
    const kb = key(String(b.id ?? ''))
    if (ka[0] !== kb[0]) return ka[0] - kb[0]
    if (ka[1] !== kb[1]) return ka[1] - kb[1]
    return ka[2].localeCompare(kb[2])
  })
}

const dimensionRows = computed<DimensionRow[]>(() => {
  const dims = scoring.value?.dimensions
  if (!dims) return []
  return Object.entries(dims).map(([name, dim]) => {
    const refs = dim?.evidence_refs ?? []
    return {
      name,
      score: dim?.score ?? null,
      status: dim?.status ?? (dim?.score == null ? 'no_evidence' : 'ok'),
      snippet: dim?.snippet ?? '',
      reason: dim?.reason ?? '',
      evidence: refs
        .map(id => evidenceById.value[id])
        .filter((item): item is EvidenceItem => !!item),
    }
  })
})

const activeRow = computed<DimensionRow | null>(() => {
  const rows = dimensionRows.value
  if (!rows.length) return null
  return rows.find(row => row.name === activeDim.value) ?? rows[0]
})

const scoredCount = computed(() => dimensionRows.value.filter(row => row.score != null).length)
const missingCount = computed(() => gaps.value?.missing.length ?? missingDimNames.value.length)
const evidenceCount = computed(() => evidencePool.value.length)

/** 数据变化后保证 activeDim 指向一个存在的维度 */
function syncActiveDim(): void {
  const rows = dimensionRows.value
  if (!rows.length) {
    activeDim.value = null
    return
  }
  if (!activeDim.value || !rows.some(row => row.name === activeDim.value)) {
    activeDim.value = (rows.find(row => row.score != null) ?? rows[0]).name
  }
}

function selectDim(name: string): void {
  activeDim.value = name
  if (!expandedDims.value.includes(name)) expandedDims.value.push(name)
}

function statusLabel(status: string): string {
  return STATUS_LABEL[status] ?? status
}

/* ---------------- 加载 ---------------- */

interface SessionPayload {
  resume_id?: number
  five_layers?: AbilityProfileData | null
  dimension_scoring?: DimensionScoring | null
  rubric_version?: string | null
  evidence_pool?: EvidenceItem[] | null
  scoring_meta?: Record<string, any> | null
}

function readSessionResult(): SessionPayload | null {
  try {
    const raw = sessionStorage.getItem(PARSE_RESULT_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw) as SessionPayload | null
    if (!parsed || typeof parsed !== 'object') return null
    if (!parsed.five_layers && !parsed.dimension_scoring) return null
    return parsed
  } catch {
    return null   // 解析失败 → 回退到接口
  }
}

/** parsed_data 可能是 { five_layers, dimension_scoring } 包裹态，也可能是五层平铺态 */
function extractFromParsedData(parsedData: Record<string, any> | null | undefined): {
  layers: AbilityProfileData | null
  dims: DimensionScoring | null
  evidence: EvidenceItem[]
} {
  if (!parsedData || typeof parsedData !== 'object') return { layers: null, dims: null, evidence: [] }
  const wrapped = parsedData.five_layers
  const dims = (parsedData.dimension_scoring ?? null) as DimensionScoring | null
  const evidence = Array.isArray(parsedData.evidence_pool)
    ? (parsedData.evidence_pool as EvidenceItem[])
    : []
  if (wrapped && typeof wrapped === 'object') {
    return { layers: wrapped as AbilityProfileData, dims, evidence }
  }
  const flat: AbilityProfileData = {
    intention: parsedData.intention,
    traits: parsedData.traits,
    practice: parsedData.practice,
    soft_skills: parsedData.soft_skills,
    hard_skills: parsedData.hard_skills,
  }
  const hasAny = LAYER_KEYS.some(key => Boolean((flat as unknown as Record<string, unknown>)[key]))
  return { layers: hasAny ? flat : null, dims, evidence }
}

async function loadRadar(): Promise<void> {
  const id = resumeId.value
  if (id == null) return
  try {
    radar.value = await profileApi.getRadarData(id)
  } catch {
    radar.value = null   // 交给 radarFromScoring 兜底
  }
}

async function loadFromSession(): Promise<boolean> {
  const payload = readSessionResult()
  if (!payload) return false
  fiveLayers.value = (payload.five_layers ?? null) as AbilityProfileData | null
  scoring.value = (payload.dimension_scoring ?? null) as DimensionScoring | null
  evidencePool.value = Array.isArray(payload.evidence_pool) ? payload.evidence_pool : []
  scoringMode.value = payload.scoring_meta?.mode ?? null
  resumeId.value = typeof payload.resume_id === 'number' ? payload.resume_id : null
  rubricVersion.value = payload.rubric_version ?? null
  if (!fiveLayers.value && !scoring.value) return false
  await loadRadar()
  return true
}

async function loadFromApi(): Promise<void> {
  try {
    const latest = await profileApi.getLatestResume()
    resumeId.value = latest.resume_id
    const detail = await profileApi.getResumeDetail(latest.resume_id)
    const extracted = extractFromParsedData(detail.parsed_data)
    fiveLayers.value = extracted.layers
    scoring.value = extracted.dims
    evidencePool.value = extracted.evidence
    await loadRadar()
    if (!fiveLayers.value && !scoring.value) isEmpty.value = true
  } catch {
    isEmpty.value = true   // 无简历（404）或接口异常 → 空状态，绝不抛出
  }
}

async function bootstrap(): Promise<void> {
  loading.value = true
  isEmpty.value = false
  try {
    const fromSession = await loadFromSession()
    if (!fromSession) await loadFromApi()
    await loadGaps()
  } catch {
    isEmpty.value = true
  } finally {
    syncActiveDim()
    loading.value = false
  }
}

onMounted(() => { void bootstrap() })

/* ---------------- 缺失维度补充面板（Step 13） ----------------
 * 用户拍板：缺哪一维就把**该填的内容**给他填（不是自评分数）；
 * 确实没有就勾「暂时没有」（枚举回答，后端记 declared_absent，不参与匹配）。
 */
const gaps = ref<PortraitGaps | null>(null)
const gapValues = ref<Record<string, Record<string, any>>>({})
const absentDims = ref<string[]>([])
const supplementing = ref(false)

/** 按缺失清单重建表单模型：每次 gaps 变化都必须重建，否则模板访问 undefined[field] 会崩 */
function initGapValues(res: PortraitGaps | null): void {
  const next: Record<string, Record<string, any>> = {}
  for (const gap of res?.missing ?? []) {
    const init: Record<string, any> = {}
    for (const field of gap.fields) {
      if (field.widget === 'entries' || field.widget === 'education') {
        const entries: Record<string, string> = {}
        for (const entry of field.entry_fields ?? []) entries[entry.key] = ''
        init[field.key] = entries
      } else {
        init[field.key] = ''
      }
    }
    next[gap.dimension] = init
  }
  gapValues.value = next
}

async function loadGaps(): Promise<void> {
  const id = resumeId.value
  if (id == null) { gaps.value = null; initGapValues(null); return }
  try {
    const res = await profileApi.getPortraitGaps(id)
    gaps.value = res
    initGapValues(res)
  } catch {
    gaps.value = null   // 拿不到就退回"没有补充面板"，不阻塞主流程
    initGapValues(null)
  }
}

function toggleAbsent(dim: string): void {
  const index = absentDims.value.indexOf(dim)
  if (index >= 0) absentDims.value.splice(index, 1)
  else absentDims.value.push(dim)
}

function supplementPayload(): {
  items: Record<string, Record<string, any>>
  declared_absent: string[]
} {
  const items: Record<string, Record<string, any>> = {}
  for (const gap of gaps.value?.missing ?? []) {
    if (absentDims.value.includes(gap.dimension)) continue
    const values = gapValues.value[gap.dimension] ?? {}
    const cleaned: Record<string, any> = {}
    for (const [key, value] of Object.entries(values)) {
      if (typeof value === 'string' && value.trim()) cleaned[key] = value.trim()
      else if (value && typeof value === 'object' && Object.keys(value).length) cleaned[key] = value
    }
    if (Object.keys(cleaned).length) items[gap.dimension] = cleaned
  }
  return { items, declared_absent: [...absentDims.value] }
}

async function submitSupplement(): Promise<void> {
  const id = resumeId.value
  if (id == null || supplementing.value) return
  const payload = supplementPayload()
  if (!Object.keys(payload.items).length && !payload.declared_absent.length) {
    ElMessage.warning('请至少填写一项，或勾选「暂时没有」')
    return
  }
  supplementing.value = true
  try {
    const res = await profileApi.submitSupplement(id, payload)
    gaps.value = res
    if (res.five_layers) fiveLayers.value = res.five_layers
    if (res.dimension_scoring) scoring.value = res.dimension_scoring
    // 补评会新增 user_supplement 证据：刷新一次详情，保证「依据」里能看到
    try {
      const detail = await profileApi.getResumeDetail(id)
      const extracted = extractFromParsedData(detail.parsed_data)
      evidencePool.value = extracted.evidence
    } catch {
      /* 刷新证据失败不影响补评结果 */
    }
    await loadRadar()
    absentDims.value = []
    initGapValues(res)   // 补评后可能仍有缺维：按最新 gaps 重建表单，避免 v-model 取到 undefined
    syncActiveDim()
    if (res.complete) {
      ElMessage.success('已补齐，现在可以生成画像了')
    } else if (res.missing?.length) {
      ElMessage.info(`还有 ${res.missing.length} 个维度缺证据，可继续补充，或勾选「暂时没有」`)
    }
  } catch (err) {
    ElMessage.error(errorMessage(err))
  } finally {
    supplementing.value = false
  }
}

/* ---------------- 确认回填并生成快照 ---------------- */

function clearParseResult(): void {
  try {
    sessionStorage.removeItem(PARSE_RESULT_KEY)
  } catch {
    /* sessionStorage 不可用时忽略 */
  }
}

function errorMessage(err: unknown): string {
  const e = err as { response?: { data?: { detail?: unknown } } } | null
  const detail = e?.response?.data?.detail
  if (typeof detail === 'string' && detail.trim()) return detail
  // 快照闸门 422 的 detail 是对象（{code, message, missing…}），要把人话带出来
  if (detail && typeof detail === 'object') {
    const obj = detail as { message?: string; code?: string }
    if (obj.message) return obj.message
    if (obj.code === 'PORTRAIT_INCOMPLETE') return '画像还不完整，请先补全缺失维度'
  }
  return '画像生成失败'
}

/** 是不是"画像不完整"错误（422 + code） */
function isPortraitIncomplete(err: unknown): boolean {
  const e = err as { response?: { data?: { detail?: unknown } } } | null
  const detail = e?.response?.data?.detail
  return !!detail && typeof detail === 'object' &&
    (detail as { code?: string }).code === 'PORTRAIT_INCOMPLETE'
}

async function confirmAndSnapshot(): Promise<void> {
  if (!hasPortrait.value || confirming.value) return
  confirming.value = true
  try {
    const layers = fiveLayers.value ?? {}
    const scoringValue = scoring.value
    // 六维分数需要 **扁平** {维度名: 分数} 映射：后端 _candidate_scores() 直接读
    // snapshot.six_dim_scores_json 的 key 作为维度名做逐维对比（R-11.7）。
    const sixDimFlat: Record<string, number> = {}
    for (const [dimName, detail] of Object.entries(scoringValue?.dimensions ?? {})) {
      // ⚠️ null = 该维在简历里没有可指认证据：**不要写 0**
      if (detail?.score == null) continue
      sixDimFlat[dimName] = Number(detail.score)
    }
    // 「暂时没有」的声明由补评接口写入 profile；PUT 是整表覆盖，
    // 这里必须显式带上，否则确认回填会把 declared_absent 冲掉 → 再次报缺维。
    let absent = [...(gaps.value?.declared_absent ?? [])]
    try {
      const server = await profileApi.getProfile()
      const existing = server.resume_form?.portrait_absent
      if (Array.isArray(existing)) {
        absent = Array.from(new Set([...absent, ...existing]))
      }
    } catch {
      /* 取不到服务端声明时，至少保留当前 gaps 的声明 */
    }
    const resumeForm = {
      ...layers,
      five_layers: layers,
      dimension_scoring: scoringValue ?? {},
      six_dim_scores: sixDimFlat,
      portrait_absent: absent,
      rubric_version: rubricVersion.value ?? undefined,
      // 证据池：**稳定排序**后再提交，否则同一画像会被判成"form 变了"而重复建快照
      evidence_pool: sortedEvidence(evidencePool.value),
      scoring_mode: scoringMode.value ?? undefined,
    }
    await profileApi.updateProfile(resumeForm as Record<string, any>)
    const task = await profileApi.createSnapshot()
    snapshotAbort.value?.abort()
    const controller = new AbortController()
    snapshotAbort.value = controller
    const res = await profileApi.pollSnapshot(task.task_id, 20, 1000, controller.signal)
    if (res.ok) {
      journey.setGuideStep('match')
      try {
        await journey.fetchStatus()
      } catch {
        /* 离线等场景忽略 */
      }
      clearParseResult()
      ElMessage.success('画像已生成')
      router.push('/guide/match')
    } else {
      ElMessage.error(res.message || '画像生成失败')
    }
  } catch (err) {
    ElMessage.error(errorMessage(err))
    if (isPortraitIncomplete(err)) void loadGaps()
  } finally {
    confirming.value = false
    snapshotAbort.value = null
  }
}

onBeforeUnmount(() => {
  snapshotAbort.value?.abort()
  snapshotAbort.value = null
})
</script>

<template>
  <div class="parse-page">
    <header class="ghead">
      <div>
        <span class="u-kicker">STEP 02 / PARSING</span>
        <h2 class="u-h1 gtitle">画像解析</h2>
        <p class="gdesc">
          左侧是五层画像（可逐层核对来源），右侧是六维评分。点右侧任一维度行，下方证据链会同步切换。
        </p>
      </div>
      <button type="button" class="u-btn u-btn--sec u-btn--sm" @click="router.push('/guide/resume')">
        重新上传
      </button>
    </header>

    <div v-if="loading" class="state-box">
      <el-icon class="is-loading" :size="24"><Refresh /></el-icon>
      <p class="state-text">正在加载解析结果…</p>
    </div>

    <EmptyState
      v-else-if="isEmpty && !hasPortrait"
      :icon="Search"
      title="还没有解析结果"
      description="先上传简历完成解析，再回到这一步确认画像。"
      show-action
      action-text="去上传简历"
      @action="router.push('/guide/resume')"
    />

    <template v-else>
      <div class="parse-grid">
        <!-- 左：五层 -->
        <section class="u-card layers-card">
          <div class="card-head">
            <h3 class="u-h3">五层能力画像</h3>
            <span class="u-tag" :class="filledLayerCount === 5 ? 'u-tag--ok' : 'u-tag--muted'">
              已填充 {{ filledLayerCount }} / 5
            </span>
          </div>
          <PortraitFiveLayers :five-layers="fiveLayers" compact :max-items="6" clamp />
        </section>

        <!-- 右：雷达 + 证据 + 完整度 -->
        <div class="right-col">
          <section class="u-card radar-card">
            <div class="card-head">
              <h3 class="u-h3">六维能力</h3>
              <span class="total-score">
                <b class="u-num">{{ scoring?.total_dim_score ?? '—' }}</b>
                <span>加权总分 / 10</span>
              </span>
            </div>

            <RadarChart :data="radarData" height="270px" />

            <p v-if="missingDimNames.length" class="dim-missing">
              缺维（无证据，不计分、不画 0）：{{ missingDimNames.join('、') }}
            </p>
            <p class="radar-hint">点下方维度行，切换证据链</p>

            <ul v-if="dimensionRows.length" class="dim-list">
              <li
                v-for="row in dimensionRows"
                :key="row.name"
                class="dim-row"
                :class="{ 'is-active': row.name === activeRow?.name, 'is-null': row.score == null }"
              >
                <button type="button" class="dim-summary" @click="selectDim(row.name)">
                  <span class="dim-name">{{ row.name }}</span>
                  <span class="dim-value u-num">{{ row.score == null ? '无证据' : row.score }}</span>
                  <span class="dim-status">{{ statusLabel(row.status) }}</span>
                </button>
              </li>
            </ul>
          </section>

          <section class="u-card u-card-pad dossier-card">
            <div v-if="activeRow" class="dossier">
              <div class="card-head">
                <h3 class="u-h3">{{ activeRow.name }} · 证据链</h3>
                <span class="dossier-score u-num">{{ activeRow.score == null ? '缺维' : activeRow.score }}</span>
              </div>
              <p v-if="activeRow.snippet" class="dossier-line">
                <span class="line-key">摘句</span>{{ activeRow.snippet }}
              </p>
              <p v-if="activeRow.reason" class="dossier-line">
                <span class="line-key">理由</span>{{ activeRow.reason }}
              </p>
              <p v-if="activeRow.status === 'failed'" class="dossier-warn">该维打分失败，可在下方补充面板重试。</p>

              <ul v-if="activeRow.evidence.length" class="evidence-list">
                <li v-for="ev in activeRow.evidence" :key="ev.id" class="evidence-item">
                  <span class="evidence-id u-num">[{{ ev.id }}]</span>
                  <span class="evidence-body">
                    <b>{{ ev.title || ev.type }}</b>
                    <span>{{ ev.text }}</span>
                  </span>
                </li>
              </ul>
              <p v-else class="dossier-empty">
                该维没有引用证据条目{{ activeRow.score == null ? '（所以记为缺维）' : '' }}
              </p>
            </div>
            <p v-else class="dossier-empty">还没有可展示的维度评分</p>
          </section>

          <section class="u-card u-card-pad check-card">
            <h3 class="u-h3">完整度检查</h3>
            <div class="check-rows">
              <div><span>已评分维度</span><b class="u-num">{{ scoredCount }} / {{ dimensionRows.length || 6 }}</b></div>
              <div><span>缺维</span><b class="u-num">{{ missingCount }} 个</b></div>
              <div><span>证据覆盖</span><b class="u-num">{{ evidenceCount }} 条</b></div>
              <div><span>评分口径</span><b>{{ rubricVersion ?? '未标注' }}</b></div>
            </div>
          </section>
        </div>
      </div>

      <!-- 缺维补充 -->
      <section v-if="gaps && gaps.missing.length" class="u-card u-card-pad gap-panel">
        <div class="card-head">
          <h3 class="u-h3">补全画像（还缺 {{ gaps.missing.length }} 个维度）</h3>
          <span class="u-tag u-tag--warn">可先用「暂时没有」跳过</span>
        </div>
        <p class="gap-intro">
          这些维度在简历里没找到证据。补一句具体内容就能算分；确实没有，勾选「暂时没有」即可（该维不计入匹配）。
        </p>

        <div v-for="gap in gaps.missing" :key="gap.dimension" class="gap-block">
          <h4 class="gap-name">{{ gap.dimension }}</h4>
          <p class="gap-hint">{{ gap.hint }}</p>
          <template v-if="!absentDims.includes(gap.dimension) && gapValues[gap.dimension]">
            <div v-for="field in gap.fields" :key="field.key" class="gap-field">
              <span class="gap-label">{{ field.label }}</span>
              <template v-if="field.entry_fields">
                <el-input
                  v-for="entry in field.entry_fields"
                  :key="entry.key"
                  v-model="gapValues[gap.dimension][field.key][entry.key]"
                  :placeholder="entry.label"
                  class="entry-input"
                />
              </template>
              <el-input
                v-else
                v-model="gapValues[gap.dimension][field.key]"
                :type="field.widget === 'textarea' ? 'textarea' : 'text'"
                :placeholder="field.widget === 'tags' ? '用顿号或逗号分隔' : ''"
              />
            </div>
          </template>
          <el-checkbox
            :model-value="absentDims.includes(gap.dimension)"
            @change="toggleAbsent(gap.dimension)"
          >
            {{ gap.declared_absent_label }}
          </el-checkbox>
        </div>

        <el-button :loading="supplementing" @click="submitSupplement">保存补充并重新评分</el-button>
      </section>

      <div class="confirm-bar">
        <p class="confirm-hint">
          <template v-if="missingCount > 0">还有 {{ missingCount }} 个维度缺证据；补全或勾「暂时没有」后可直接生成画像。</template>
          <template v-else>画像完整，生成后会冻结为一份快照。</template>
        </p>
        <el-button
          type="primary"
          class="confirm-btn"
          :loading="confirming"
          :disabled="!hasPortrait"
          @click="confirmAndSnapshot"
        >
          确认回填并生成画像
        </el-button>
      </div>
    </template>
  </div>
</template>

<style scoped>
.parse-page {
  display: flex;
  flex-direction: column;
  gap: 18px;
  padding-bottom: 72px;
}
.ghead {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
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

/* 状态区 */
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

/* 两栏 */
.parse-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.15fr) minmax(0, 0.85fr);
  gap: 16px;
  align-items: start;
}
.layers-card {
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

.right-col {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-width: 0;
}
.radar-card {
  padding: 16px;
}
.total-score {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  line-height: 1.1;
}
.total-score b {
  font-size: 20px;
  font-weight: 700;
  letter-spacing: -0.03em;
  color: var(--ink);
}
.total-score span {
  margin-top: 2px;
  font-size: 9px;
  color: var(--ink-3);
}
.dim-missing {
  margin: 6px 0 0;
  font-size: 10.5px;
  line-height: 1.6;
  color: var(--warn);
}
.radar-hint {
  margin: 4px 0 0;
  font-size: 9.5px;
  color: var(--ink-3);
}
.dim-list {
  list-style: none;
  margin: 10px 0 0;
  padding: 10px 0 0;
  border-top: 1px solid var(--line-2);
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.dim-row {
  border-radius: var(--r-xs);
  transition: background 0.16s;
}
.dim-row:hover {
  background: var(--surface-3);
}
.dim-row.is-active {
  background: var(--acc-soft);
}
.dim-summary {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 7px 9px;
  border: 0;
  background: transparent;
  font-family: inherit;
  font-size: 11.5px;
  color: var(--ink-2);
  cursor: pointer;
  text-align: left;
}
.dim-name {
  font-weight: 600;
  color: var(--ink);
}
.dim-value {
  margin-left: auto;
  font-size: 11.5px;
  color: var(--acc);
}
.dim-row.is-null .dim-value {
  color: var(--ink-3);
  font-family: inherit;
}
.dim-status {
  flex: none;
  min-width: 56px;
  text-align: right;
  font-size: 9.5px;
  color: var(--ink-3);
}

/* 证据链 */
.dossier {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.dossier-score {
  font-size: 18px;
  font-weight: 700;
  color: var(--acc);
}
.dossier-line {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.8;
  color: var(--ink-2);
}
.line-key {
  display: inline-block;
  min-width: 34px;
  margin-right: 6px;
  font-size: 9.5px;
  color: var(--ink-3);
}
.dossier-warn {
  margin: 0;
  font-size: 11px;
  color: var(--warn);
}
.evidence-list {
  list-style: none;
  margin: 4px 0 0;
  padding: 10px 0 0;
  border-top: 1px solid var(--line-2);
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.evidence-item {
  display: flex;
  gap: 8px;
  font-size: 10.5px;
  line-height: 1.7;
}
.evidence-id {
  flex: none;
  font-size: 9.5px;
  color: var(--acc);
  padding-top: 1px;
}
.evidence-body {
  display: flex;
  flex-direction: column;
  gap: 2px;
  color: var(--ink-2);
}
.evidence-body b {
  font-weight: 600;
  color: var(--ink);
}
.dossier-empty {
  margin: 0;
  font-size: 11px;
  color: var(--ink-3);
}

/* 完整度 */
.check-rows {
  display: flex;
  flex-direction: column;
}
.check-rows div {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 7px 0;
  border-bottom: 1px solid var(--line-2);
  font-size: 11px;
  color: var(--ink-2);
}
.check-rows div:last-child {
  border-bottom: none;
}
.check-rows b {
  font-weight: 600;
  color: var(--ink);
}

/* 补充面板 */
.gap-panel {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.gap-intro {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.8;
  color: var(--ink-3);
}
.gap-block {
  padding: 12px;
  border: 1px solid var(--line-2);
  border-radius: var(--r-sm);
  background: var(--surface-2);
}
.gap-name {
  margin: 0;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--ink);
}
.gap-hint {
  margin: 4px 0 8px;
  font-size: 10.5px;
  color: var(--ink-3);
}
.gap-field {
  display: flex;
  flex-direction: column;
  gap: 5px;
  margin-bottom: 8px;
}
.gap-label {
  font-size: 10.5px;
  color: var(--ink-3);
}
.entry-input {
  margin-bottom: 4px;
}

/* 底部操作 */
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
  line-height: 1.7;
  color: var(--ink-3);
}
.confirm-btn {
  flex: none;
  border-radius: var(--r-sm);
  font-weight: 600;
}

@media (max-width: 1080px) {
  .parse-grid {
    grid-template-columns: 1fr;
  }
}
@media (max-width: 760px) {
  .ghead {
    flex-direction: column;
  }
  .confirm-bar {
    flex-direction: column;
    align-items: stretch;
  }
}
</style>
