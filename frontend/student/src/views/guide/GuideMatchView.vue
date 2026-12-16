<script setup lang="ts">
/**
 * 引导第 3 步：人岗匹配选岗
 * 1) 取画像快照 ID（journey.snapshotId，缺失时 fetchStatus 兜底）
 * 2) POST /matching/run { profile_snapshot_id, top_k: 10 }（results 最多 3 条，match_score 为 0~1 比例）
 * 3) 逐个拉取岗位详情（单项失败仅该项降级，不影响其余卡片）
 * 4) 确认 → localStorage('guide.matching_results')（保留 analysis）+ 'guide.selected_job' 种子 → setGuideStep('career')
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Folder, FolderOpened, Refresh, Search, WarningFilled } from '@element-plus/icons-vue'
import { matchingApi, type MatchRunResponse } from '@/api/matching'
import { jobsApi, type JobProfileResponse } from '@/api/jobs'
import { useJourneyStore } from '@/stores/journey'
import RingGauge from '@/components/RingGauge.vue'
import EmptyState from '@/components/EmptyState.vue'

/* 第 4 步 GuideCareerView 复用本类型（保持与匹配契约同构） */
export type MatchedItem = MatchRunResponse['results'][number]

const MATCHING_RESULTS_KEY = 'guide.matching_results'
const SELECTED_JOB_KEY = 'guide.selected_job'

/** 上一次自动匹配用的快照：同快照重进本页不重复发起；换快照（重新生成画像）会重新匹配 */
let lastRunSnapshotId: number | null = null

const router = useRouter()
const journey = useJourneyStore()

const loading = ref(false)
const confirming = ref(false)
const matches = ref<MatchedItem[]>([])
const jobDetails = ref<Record<number, JobProfileResponse | null>>({})
const error = ref('')
const snapshotMissing = ref(false)
/** 本次匹配是否走了兜底（2026-10-24）：null = 正常命中，否则是降级级别 */
const fallback = ref<string | null>(null)
/** 后端严格模式拒绝：两侧画像量程不一致，本轮没有结果（不能当成 0 个匹配） */
const scaleMismatch = ref(false)

/** 降级级别 → 给学生看的一句人话（与后端 `job_matcher` 的 FALLBACK_NOTES 对齐） */
const FALLBACK_HINTS: Record<string, string> = {
  relaxed_distance: '本次放宽了相似度阈值（原阈值下没有岗位命中），结果仅供参考。',
  rule_only: '本次未使用向量相似度（画像向量或岗位向量不可用），只按六维画像与核心技能计算，分数上限更低。',
  catalog: '当前没有可用于匹配的岗位画像，下面是库中最新入库的岗位，不代表匹配结论。',
}
const fallbackHint = computed(() => (fallback.value ? (FALLBACK_HINTS[fallback.value] ?? '') : ''))

/** 匹配失败只置 error（axios 拦截器已对非 401 弹一次提示，此处不再重复 toast） */
function handleMatchError(err: unknown): void {
  const detail = (err as { response?: { data?: { detail?: unknown } } } | null)?.response?.data?.detail
  error.value = typeof detail === 'string' && detail.trim() ? detail : '匹配失败，请重试'
}

/** 快照 ID：优先 store，其次 fetchStatus 后重读（401 时 fetchStatus 会抛，单独兜底） */
async function resolveSnapshotId(): Promise<number | null> {
  if (journey.snapshotId != null) return journey.snapshotId
  try {
    await journey.fetchStatus()
  } catch {
    /* 离线 / 401 等：重读 store，仍为空则走缺失分支 */
  }
  return journey.snapshotId ?? null
}

async function loadJobDetails(items: MatchedItem[]): Promise<void> {
  const entries = await Promise.all(
    items.map(async (item): Promise<[number, JobProfileResponse | null]> => {
      try {
        return [item.job_profile_id, await jobsApi.getDetail(item.job_profile_id)]
      } catch {
        return [item.job_profile_id, null]   // 单个岗位详情失败仅降级该卡片
      }
    }),
  )
  jobDetails.value = Object.fromEntries(entries)
}

/** 重新匹配：清空结果 → 解析快照 → 拉详情（单项失败不阻断） */
async function runMatch(forcedSnapshotId?: number): Promise<void> {
  if (loading.value) return
  loading.value = true
  error.value = ''
  snapshotMissing.value = false
  scaleMismatch.value = false
  matches.value = []
  jobDetails.value = {}
  fallback.value = null
  collapsedGroups.value = {}
  try {
    const snapshotId = forcedSnapshotId ?? (await resolveSnapshotId())
    if (snapshotId == null) {
      snapshotMissing.value = true
      return
    }
    lastRunSnapshotId = snapshotId
    // top_k=20：落库候选更多，岗位库/推荐岗位能覆盖到更多岗位；
    // 报告仍只取前 3（后端 results=items[:3]）
    const res = await matchingApi.runMatch(snapshotId, 20)
    // 严格模式：量程不一致 → results 为空且带 scale_mismatch，必须明确告知而不是显示"0 个岗位"
    if (res?.scale_mismatch) {
      scaleMismatch.value = true
      error.value = res.message || '画像量表与岗位量表版本不一致，无法混算，请重新生成画像后再匹配'
      return
    }
    const items = Array.isArray(res?.results) ? res.results : []   // results 可能为 []（岗位向量库为空）
    fallback.value = res?.fallback ?? null
    matches.value = items
    if (items.length > 0) await loadJobDetails(items)
  } catch (err) {
    handleMatchError(err)
  } finally {
    loading.value = false
  }
}

/** 首次进入自动匹配一次；同快照重进不再重复发起，换快照则重新跑 */
async function bootstrap(): Promise<void> {
  const snapshotId = await resolveSnapshotId()
  if (snapshotId == null) {
    snapshotMissing.value = true
    return
  }
  if (lastRunSnapshotId === snapshotId) return
  await runMatch(snapshotId)
}

onMounted(() => { void bootstrap() })

function formatPercent(value: number | null | undefined): string {
  return value == null ? '—' : `${Math.round(value * 100)}%`
}

function formatSummary(summary: string | null, max = 90): string {
  const text = (summary ?? '').trim()
  return text.length > max ? `${text.slice(0, max)}…` : text
}

function detailOf(id: number): JobProfileResponse | null {
  return jobDetails.value[id] ?? null
}

function percentOf(item: MatchedItem): number {
  return Math.round((Number.isFinite(item.match_score) ? item.match_score : 0) * 100)
}

/** 逐维度渲染行：进度条按匹配比例，数值直接给百分比 */
function dimensionRows(item: MatchedItem) {
  return Object.entries(item.analysis?.dimension_matches ?? {}).map(([key, detail]) => ({
    key,
    ratio: Math.round((Number(detail.match_ratio) || 0) * 100),
  }))
}

const hasMatches = computed(() => matches.value.length > 0)

/** 岗位二级树展示：按大类文件夹分组（保留原始排名 index，组内顺序即匹配分从高到低） */
interface MatchGroup {
  key: string
  category: string
  items: { item: MatchedItem; index: number }[]
}
const groupedMatches = computed<MatchGroup[]>(() => {
  const groups: MatchGroup[] = []
  const map = new Map<string, MatchGroup>()
  matches.value.forEach((item, index) => {
    const category = item.category_title || '其他岗位'
    let group = map.get(category)
    if (!group) {
      group = { key: category, category, items: [] }
      map.set(category, group)
      groups.push(group)
    }
    group.items.push({ item, index })
  })
  return groups
})
/** 折叠状态（默认全部展开）；重新匹配时清空 */
const collapsedGroups = ref<Record<string, boolean>>({})
function toggleGroup(key: string): void {
  collapsedGroups.value = { ...collapsedGroups.value, [key]: !collapsedGroups.value[key] }
}

function goBack(): void {
  void router.push('/guide/parse')
}

function confirmSelection(): void {
  if (!hasMatches.value || confirming.value) return
  const top = matches.value[0]
  confirming.value = true
  try {
    localStorage.setItem(
      MATCHING_RESULTS_KEY,
      JSON.stringify(matches.value.map(m => ({
        job_profile_id: m.job_profile_id,
        match_score: m.match_score,
        // 策略页要用逐维对比：这里丢掉 analysis 会导致第 4 步永远「暂无维度对比数据」
        analysis: m.analysis ?? null,
      }))),
    )
    localStorage.setItem(
      SELECTED_JOB_KEY,
      JSON.stringify({
        job_profile_id: top.job_profile_id,
        title: detailOf(top.job_profile_id)?.title ?? '',
      }),
    )
  } catch (e) {
    console.warn('[guide-match] 选岗结果缓存失败，流程继续', e)
    ElMessage.warning('选岗结果本地缓存失败，后续步骤可能需要重新匹配')
  }
  journey.setGuideStep('career')
  void router.push('/guide/career').finally(() => { confirming.value = false })
}
</script>

<template>
  <div class="guide-page">
    <header class="ghead">
      <div>
        <span class="u-kicker">STEP 03 / SELECT</span>
        <h2 class="u-h1 gtitle">选择岗位</h2>
        <p class="gdesc">
          已按你的画像快照匹配出最契合的岗位。确认后进入匹配策略，挑选 1 个主攻岗。
        </p>
      </div>
      <button type="button" class="u-btn u-btn--sec u-btn--sm" @click="goBack">上一步</button>
    </header>

    <div v-if="loading" class="state-box">
      <el-icon class="is-loading" :size="24"><Refresh /></el-icon>
      <p class="state-text">正在执行人岗匹配…</p>
    </div>

    <EmptyState
      v-else-if="snapshotMissing"
      :icon="WarningFilled"
      title="尚未生成画像快照"
      description="需要先完成画像解析并生成快照，才能执行人岗匹配。"
      show-action
      action-text="回到画像解析"
      @action="router.push('/guide/parse')"
    />

    <EmptyState
      v-else-if="error"
      :icon="WarningFilled"
      :title="scaleMismatch ? '画像与岗位量表不一致' : '匹配失败'"
      :description="error"
      show-action
      action-text="重试匹配"
      @action="runMatch"
    />

    <EmptyState
      v-else-if="!hasMatches"
      :icon="Search"
      title="暂无匹配岗位"
      description="岗位库还没有可用的岗位向量，或本次匹配没有返回结果。可稍后重新匹配，或先请管理员补充岗位库。"
      show-action
      action-text="重新匹配"
      @action="runMatch"
    />

    <template v-else>
      <div v-if="fallbackHint" class="fallback-banner" role="status">
        <span class="fb-key">提示</span>
        <span>{{ fallbackHint }}</span>
      </div>

      <div class="match-groups">
        <section v-for="group in groupedMatches" :key="group.key" class="match-group">
          <button type="button" class="group-head" @click="toggleGroup(group.key)">
            <el-icon class="gh-icon">
              <FolderOpened v-if="!collapsedGroups[group.key]" />
              <Folder v-else />
            </el-icon>
            <span class="gh-title">{{ group.category }}</span>
            <span class="gh-count">{{ group.items.length }} 个岗位</span>
            <span class="gh-meta">
              最高 {{ percentOf(group.items[0].item) }}%
              <span class="gh-arrow">{{ collapsedGroups[group.key] ? '展开' : '收起' }}</span>
            </span>
          </button>
          <div v-show="!collapsedGroups[group.key]" class="match-list">
            <article
              v-for="entry in group.items"
              :key="entry.item.job_profile_id"
              class="u-card match-card"
            >
              <div class="mc-head">
                <span class="mc-rank u-num">{{ String(entry.index + 1).padStart(2, '0') }}</span>
                <div class="mc-titles">
                  <p v-if="entry.item.path && entry.item.path.length" class="mc-path">
                    {{ entry.item.path.join(' › ') }}
                  </p>
                  <h3>{{ detailOf(entry.item.job_profile_id)?.title || `岗位 #${entry.item.job_profile_id}` }}</h3>
                  <p>
                    <template v-if="detailOf(entry.item.job_profile_id)">
                      {{ detailOf(entry.item.job_profile_id)?.industry || '行业未标注' }}
                      · {{ detailOf(entry.item.job_profile_id)?.level || '等级未标注' }}
                      · {{ detailOf(entry.item.job_profile_id)?.salary_range || '薪资面议' }}
                    </template>
                    <template v-else>岗位详情暂时获取失败，仅展示匹配分数</template>
                  </p>
                </div>
                <RingGauge :value="percentOf(entry.item)" label="匹配" unit="%" :size="66" />
              </div>

              <p
                v-if="formatSummary(detailOf(entry.item.job_profile_id)?.summary ?? null)"
                class="mc-summary"
              >
                {{ formatSummary(detailOf(entry.item.job_profile_id)?.summary ?? null) }}
              </p>

              <div v-if="detailOf(entry.item.job_profile_id)" class="mc-tags">
                <span v-if="detailOf(entry.item.job_profile_id)?.education_requirement" class="u-tag">
                  {{ detailOf(entry.item.job_profile_id)?.education_requirement }}
                </span>
                <span v-if="detailOf(entry.item.job_profile_id)?.experience_requirement" class="u-tag">
                  {{ detailOf(entry.item.job_profile_id)?.experience_requirement }}
                </span>
                <span class="u-tag u-tag--acc">匹配度 {{ percentOf(entry.item) }}%</span>
              </div>

              <div class="mc-dims">
                <div class="mc-dims-head">
                  <span>六维契合度</span>
                  <span class="mc-meta">
                    向量 {{ formatPercent(entry.item.analysis?.vector_similarity) }}
                    · 维度 {{ formatPercent(entry.item.analysis?.dimension_score) }}
                  </span>
                </div>
                <div v-if="dimensionRows(entry.item).length" class="mc-dim-list">
                  <div v-for="row in dimensionRows(entry.item)" :key="row.key" class="mc-dim">
                    <span class="mc-dim-name">{{ row.key }}</span>
                    <div class="mc-bar"><i :style="{ width: `${row.ratio}%` }" /></div>
                    <b class="u-num">{{ row.ratio }}%</b>
                  </div>
                </div>
                <p v-else class="mc-empty">本次匹配未返回维度明细</p>
              </div>
            </article>
          </div>
        </section>
      </div>

      <div class="confirm-bar">
        <p class="confirm-hint">
          已匹配 {{ matches.length }} 个岗位；确认后进入策略页，从中挑 1 个主攻岗。
        </p>
        <el-button
          type="primary"
          class="confirm-btn"
          :loading="confirming"
          :disabled="!hasMatches"
          @click="confirmSelection"
        >
          确认选这些岗位
        </el-button>
      </div>
    </template>
  </div>
</template>

<style scoped>
.guide-page {
  display: flex;
  flex-direction: column;
  gap: 18px;
  padding-bottom: 76px;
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

/* 降级提示 */
.fallback-banner {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 11px 14px;
  border: 1px solid rgba(245, 158, 11, 0.28);
  border-radius: var(--r-sm);
  background: rgba(245, 158, 11, 0.08);
  font-size: 11.5px;
  line-height: 1.8;
  color: #8a5a00;
}
.fb-key {
  flex: none;
  font-weight: 700;
}

/* 岗位树分组（大类文件夹 › 细分岗位卡片） */
.match-groups {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.match-group {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.group-head {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 10px 14px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface);
  font-family: inherit;
  text-align: left;
  cursor: pointer;
  transition: background 0.15s;
}
.group-head:hover {
  background: var(--surface-3);
}
.gh-icon {
  flex: none;
  font-size: 16px;
  color: #e6a23c;
}
.gh-title {
  font-size: 13px;
  font-weight: 700;
  color: var(--ink);
}
.gh-count {
  font-size: 10.5px;
  color: var(--ink-3);
}
.gh-meta {
  margin-left: auto;
  font-size: 10.5px;
  color: var(--ink-3);
}
.gh-arrow {
  margin-left: 8px;
  color: var(--acc);
}

/* 岗位卡 */
.match-list {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.match-card {
  padding: 18px;
}
.mc-path {
  margin: 0 0 4px;
  font-size: 10px;
  letter-spacing: 0.02em;
  color: var(--acc);
}
.mc-head {
  display: flex;
  align-items: flex-start;
  gap: 12px;
}
.mc-rank {
  flex: none;
  font-size: 10px;
  color: var(--acc);
  padding-top: 4px;
}
.mc-titles {
  flex: 1;
  min-width: 0;
}
.mc-titles h3 {
  margin: 0;
  font-size: 16px;
  font-weight: 700;
  letter-spacing: -0.02em;
  color: var(--ink);
}
.mc-titles p {
  margin: 4px 0 0;
  font-size: 11px;
  color: var(--ink-3);
}
.mc-summary {
  margin: 10px 0 0;
  font-size: 11.5px;
  line-height: 1.85;
  color: var(--ink-2);
}
.mc-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 10px;
}
.mc-dims {
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px solid var(--line-2);
}
.mc-dims-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  font-size: 10.5px;
  color: var(--ink-3);
}
.mc-meta {
  font-family: var(--font-mono);
  font-size: 9.5px;
}
.mc-dim-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 9px;
}
.mc-dim {
  display: grid;
  grid-template-columns: 74px 1fr 38px;
  align-items: center;
  gap: 9px;
  font-size: 10.5px;
  color: var(--ink-2);
}
.mc-dim-name {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.mc-bar {
  height: 5px;
  border-radius: 3px;
  background: var(--line-2);
  overflow: hidden;
}
.mc-bar i {
  display: block;
  height: 100%;
  border-radius: 3px;
  background: linear-gradient(90deg, var(--acc), var(--acc-fill));
}
.mc-dim b {
  text-align: right;
  font-size: 10px;
  font-weight: 600;
  color: var(--ink);
}
.mc-empty {
  margin: 8px 0 0;
  font-size: 10.5px;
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
