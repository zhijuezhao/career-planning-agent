<script setup lang="ts">
/**
 * 欢迎页：扇形「行业方向」手牌（参考 detail-4-cards-fan）
 *
 * 数据全部来自后端 `GET /jobs/facets`：
 * - 行业数 ≥ 3 → 每个行业一张牌
 * - 行业数 1–2 → 行业牌 + 一张真实的「全部方向」牌（后端 overall 聚合）
 * - 没有行业数据 / 接口失败 → 退化为「五层画像」牌，并在页脚说明原因
 *
 * 刻意不显示匹配度：没有用户画像时不存在这个值。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import CardFan from '@/components/CardFan.vue'
import RingGauge from '@/components/RingGauge.vue'
import { jobsApi, type JobFacetsResponse } from '@/api/jobs'
import { useJourneyStore } from '@/stores/journey'
import { getToken } from '@/api/auth'

interface WelcomeCard {
  key: string
  title: string
  subtitle: string
  color: string
  /** 牌面底部主数字与单位 */
  count: number
  countLabel: string
  ringValue: number | null
  ringLabel: string
  tags: string[]
  kpis: { label: string; value: string }[]
  levels: { name: string; count: number }[]
  companies: string[]
  note: string
  /** 抽中后写入的行业偏好（空 = 不写，例如五层牌） */
  industry: string
  /** 抽中后写入的层级偏好（初级/中级/高级；行业牌与五层牌为空） */
  level?: string
}

const LAYERS = [
  { key: 'intention', title: '意向层', hint: '目标行业 / 岗位 / 城市 / 薪资' },
  { key: 'traits', title: '特质层', hint: '性格标签 / 擅长方向 / 价值观' },
  { key: 'practice', title: '实践层', hint: '实习 / 项目 / 竞赛 / 校园经历' },
  { key: 'soft_skills', title: '软技能层', hint: '沟通 / 协作 / 抗压 / 学习' },
  { key: 'hard_skills', title: '硬技能层', hint: '专业技能 / 学历 / 证书' },
] as const

const COLORS = ['#2563eb', '#0ea5e9', '#84cc16', '#f59e0b', '#8b5cf6', '#ef4444']

const router = useRouter()
const journey = useJourneyStore()

const loading = ref(true)
const facets = ref<JobFacetsResponse | null>(null)
const loadError = ref(false)
const selected = ref(-1)
/** 游客没有 token：facets 需要登录，直接展示五层画像牌并提示登录 */
const loggedIn = ref(!!getToken())

const cards = computed<WelcomeCard[]>(() => {
  const data = facets.value
  const industries = data?.industries ?? []

  // 有行业数据：行业牌；不足 3 张时用真实的「全部方向」补位
  if (industries.length > 0) {
    const list: WelcomeCard[] = industries.map((facet, index) => ({
      key: facet.industry,
      title: facet.industry,
      subtitle: `${facet.job_count} 个在招岗位`,
      color: COLORS[index % COLORS.length],
      count: facet.job_count,
      countLabel: '岗',
      ringValue: Math.round(facet.share * 100),
      ringLabel: '岗位占比',
      tags: facet.top_companies.slice(0, 2),
      kpis: [
        { label: '在招岗位', value: `${facet.job_count} 个` },
        { label: '薪资区间', value: facet.salary_range ?? '面议' },
        { label: '岗位占比', value: `${Math.round(facet.share * 100)}%` },
      ],
      levels: Object.entries(facet.level_counts).map(([name, count]) => ({ name, count })),
      companies: facet.top_companies,
      note: '用这个方向开始引导；后面选岗时，同行业岗位会标注「偏好方向」。',
      industry: facet.industry,
    }))

    if (data) {
      // 层级牌：真实聚合（整体 level_counts），跳过「不限」（等于没筛选）
      Object.entries(data.overall.level_counts)
        .filter(([name, count]) => name !== '不限' && count > 0)
        .forEach(([name, count], index) => {
          const share = data.overall.total_jobs ? count / data.overall.total_jobs : 0
          list.push({
            key: `__level_${name}__`,
            title: `${name}岗位`,
            subtitle: `全库 ${count} 个在招 ${name}岗位`,
            color: COLORS[(list.length + index) % COLORS.length],
            count,
            countLabel: '岗',
            ringValue: Math.round(share * 100),
            ringLabel: '全库占比',
            tags: data.overall.top_companies.slice(0, 2),
            kpis: [
              { label: '在招岗位', value: `${count} 个` },
              { label: '覆盖层级', value: name },
              { label: '全库占比', value: `${Math.round(share * 100)}%` },
            ],
            levels: [],
            companies: data.overall.top_companies,
            note: `只看${name}岗位；抽中后岗位库会按「${name}」筛选，画像与匹配仍按六维。`,
            industry: '',
            level: name,
          })
        })

      const overall = data.overall
      list.push({
        key: '__all__',
        title: '全部方向',
        subtitle: '先看整体盘子，再决定方向',
        color: COLORS[list.length % COLORS.length],
        count: overall.total_jobs,
        countLabel: '岗',
        ringValue: 100,
        ringLabel: '全库占比',
        tags: overall.top_companies.slice(0, 2),
        kpis: [
          { label: '在招岗位', value: `${overall.total_jobs} 个` },
          { label: '薪资区间', value: overall.salary_range ?? '面议' },
          { label: '覆盖方向', value: `${industries.length} 个行业` },
        ],
        levels: Object.entries(overall.level_counts).map(([name, count]) => ({ name, count })),
        companies: overall.top_companies,
        note: '不限定方向；引导仍会按你的简历逐层拆解，选岗时按六维匹配推荐。',
        industry: '',
      })
    }
    return list
  }

  // 没有行业数据：退化为五层画像牌（真实结构，不依赖岗位库）
  return LAYERS.map((layer, index) => ({
    key: layer.key,
    title: layer.title,
    subtitle: layer.hint,
    color: COLORS[index % COLORS.length],
    count: index + 1,
    countLabel: '/ 5 层',
    ringValue: null,
    ringLabel: '',
    tags: layer.hint.split(' / ').slice(0, 2),
    kpis: [
      { label: '结构', value: '五层画像之一' },
      { label: '来源', value: '简历原文抽取' },
      { label: '用途', value: '六维评分依据' },
    ],
    levels: [],
    companies: [],
    note: '这一层会从简历里抽成结构化字段，作为六维评分的证据来源。',
    industry: '',
  }))
})

const mode = computed(() => {
  const industries = facets.value?.industries?.length ?? 0
  return industries > 0 ? 'industry' : 'layers'
})

const totalJobs = computed(() => facets.value?.total_jobs ?? 0)
const industryCount = computed(() => facets.value?.industries?.length ?? 0)
const activeCard = computed<WelcomeCard | null>(() =>
  selected.value >= 0 ? (cards.value[selected.value] ?? null) : null,
)
const stageText = computed(() =>
  selected.value < 0
    ? `手牌 · ${cards.value.length} 张待抽`
    : `已抽取 · ${activeCard.value?.title ?? ''} · 剩 ${cards.value.length - 1} 张`,
)
const colors = computed(() => cards.value.map(card => card.color))

async function loadFacets(): Promise<void> {
  loading.value = true
  loadError.value = false
  if (!loggedIn.value) {
    facets.value = null
    loading.value = false
    return
  }
  try {
    facets.value = await jobsApi.getFacets(6)
  } catch {
    facets.value = null
    loadError.value = true
  } finally {
    loading.value = false
  }
}

function initials(title: string): string {
  return title.replace(/[^\u4e00-\u9fa5A-Za-z0-9]/g, '').slice(0, 1) || '·'
}

function selectCard(index: number): void {
  selected.value = index
}
function collapse(): void {
  selected.value = -1
}

function start(): void {
  const card = activeCard.value
  if (card?.level) {
    // 层级牌：只记层级，行业方向清空
    journey.setIndustryPref('')
    journey.setLevelPref(card.level)
  } else if (card?.industry) {
    journey.setIndustryPref(card.industry)
    journey.setLevelPref('')
  } else if (card) {
    journey.setIndustryPref('')
    journey.setLevelPref('')
  }
  router.push('/guide/resume')
}

function goBusiness(): void {
  if (!getToken()) {
    router.push('/login')
    return
  }
  router.push('/')
}

function onKeydown(event: KeyboardEvent): void {
  const total = cards.value.length
  if (!total) return
  if (event.key === 'Escape' && selected.value >= 0) {
    collapse()
    return
  }
  if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
    event.preventDefault()
    if (selected.value < 0) selectCard(0)
    else {
      const delta = event.key === 'ArrowRight' ? 1 : -1
      selectCard((selected.value + delta + total) % total)
    }
    return
  }
  if (event.key === 'Enter' && selected.value < 0) {
    selectCard(0)
  }
}

onMounted(() => {
  void loadFacets()
  window.addEventListener('keydown', onKeydown)
})
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown)
})

// 提示只在首次抽牌前出现一次（避免用户抽完还看到「点击抽取」）
function hintText(card: WelcomeCard): string {
  return card.industry ? '点击抽取 ↗' : '点击翻开 ↗'
}

const topNote = computed(() => {
  if (!loggedIn.value) return '登录后可查看按行业聚合的真实岗位方向；先看看你的五层画像结构。'
  if (loadError.value) return '岗位方向数据暂时不可用，先看看你的五层画像结构。'
  if (mode.value === 'layers') return '岗位库暂无可用的行业标注，先看看你的五层画像结构。'
  return `基于岗位库 ${totalJobs.value} 个在招岗位、${industryCount.value} 个行业方向聚合。`
})
</script>

<template>
  <div class="welcome">
    <header class="w-top">
      <div class="w-brand"><span class="w-mark">C</span><b>CareerAgent</b></div>
      <div class="w-right">
        <button class="u-btn u-btn--sec u-btn--sm" @click="goBusiness">
          {{ loggedIn ? '进入业务大厅' : '登录' }}
        </button>
        <button class="u-btn u-btn--pri u-btn--sm" @click="start">开始引导</button>
      </div>
    </header>

    <section class="w-grid">
      <div class="w-copy">
        <span class="u-kicker">AI CAREER PLANNING · 学生求职 Agent</span>
        <h1 class="w-title">先看清方向，<br />再<em>抽一张</em>开始。</h1>
        <p class="w-lede">
          {{
            loggedIn
              ? '牌面来自岗位库的真实聚合：在招数量、薪资区间、等级分布与代表公司。抽中哪张，后面的选岗就优先标注同方向岗位；没有画像前，不显示「匹配度」。'
              : '登录后可按行业方向查看真实岗位聚合（在招数量、薪资区间、代表公司）。这里先看你的简历会被拆成哪五层——每层都会成为画像与评分的依据。'
          }}
        </p>

        <div class="w-stats">
          <div>
            <b class="u-num">{{ loggedIn && !loading ? totalJobs : '—' }}</b>
            <span>在招岗位</span>
          </div>
          <div>
            <b class="u-num">{{ loggedIn && !loading ? industryCount : '—' }}</b>
            <span>行业方向</span>
          </div>
          <div>
            <b class="u-num">5</b>
            <span>画像层数</span>
          </div>
        </div>

        <div class="w-chips">
          <button
            v-for="(card, index) in cards"
            :key="card.key"
            class="u-chip"
            :class="{ 'is-on': selected === index }"
            :style="{ '--c': card.color }"
            @click="selected === index ? collapse() : selectCard(index)"
          >
            <i class="w-dot" aria-hidden="true" />
            {{ card.title }}
          </button>
        </div>

        <div class="w-keys">
          <span>← → 换牌</span><span>Enter 抽取</span><span>Esc 收回</span>
        </div>

        <p class="w-source">{{ topNote }}</p>
      </div>

      <div class="w-stage">
        <div class="w-stagebar">
          <div class="w-stage-state"><i aria-hidden="true" /><span>{{ stageText }}</span></div>
          <button v-if="selected >= 0" class="w-collapse" @click="collapse">收回牌堆</button>
        </div>

        <div v-if="loading" class="w-skeleton">
          <div v-for="n in 3" :key="n" class="w-skeleton-card" />
        </div>

        <CardFan
          v-else
          :count="cards.length"
          :selected="selected"
          :colors="colors"
          @select="selectCard"
          @collapse="collapse"
        >
          <template #face="{ index }">
            <div class="f-hand">
              <div class="f-ic">{{ initials(cards[index].title) }}</div>
              <h3 class="f-name">{{ cards[index].title }}</h3>
              <span class="f-idx">{{ String(index + 1).padStart(2, '0') }} / {{ String(cards.length).padStart(2, '0') }}</span>
              <span class="f-idx f-idx--bl" aria-hidden="true">{{ String(index + 1).padStart(2, '0') }} / {{ String(cards.length).padStart(2, '0') }}</span>

              <RingGauge
                v-if="cards[index].ringValue !== null"
                class="f-ring"
                :value="cards[index].ringValue"
                :label="cards[index].ringLabel"
                unit="%"
              />
              <div v-else class="f-big-index">{{ String(index + 1).padStart(2, '0') }}</div>

              <div class="f-foot">
                <div class="f-count">
                  <b class="u-num">{{ cards[index].count }}</b>
                  <small>{{ cards[index].countLabel }}</small>
                  <span class="f-count-label">{{ cards[index].industry ? '在招' : '位置' }}</span>
                </div>
                <div class="f-tags">
                  <span v-for="tag in cards[index].tags.slice(0, 2)" :key="tag">{{ tag }}</span>
                </div>
              </div>
              <p class="f-peek">{{ hintText(cards[index]) }}</p>
            </div>
          </template>

          <template #dossier="{ index }">
            <div class="f-doc">
              <div class="d-head">
                <div class="f-ic">{{ initials(cards[index].title) }}</div>
                <div class="d-titles">
                  <h3>{{ cards[index].title }}</h3>
                  <span class="d-sub">{{ cards[index].subtitle }}</span>
                </div>
                <span class="d-rank">{{ String(index + 1).padStart(2, '0') }} / {{ String(cards.length).padStart(2, '0') }}</span>
              </div>

              <div class="d-kpis">
                <div v-for="kpi in cards[index].kpis" :key="kpi.label">
                  <b>{{ kpi.value }}</b>
                  <span>{{ kpi.label }}</span>
                </div>
              </div>

              <div v-if="cards[index].levels.length" class="d-sec">
                <h4>等级分布</h4>
                <div v-for="level in cards[index].levels" :key="level.name" class="d-row">
                  <span>{{ level.name }}</span>
                  <div class="d-bar">
                    <i :style="{ width: `${Math.min(100, (level.count / Math.max(1, cards[index].count)) * 100)}%` }" />
                  </div>
                  <b class="u-num">{{ level.count }}</b>
                </div>
              </div>

              <div v-if="cards[index].companies.length" class="d-sec">
                <h4>代表公司</h4>
                <div class="d-tags">
                  <span v-for="company in cards[index].companies" :key="company">{{ company }}</span>
                </div>
              </div>

              <div class="d-sec">
                <h4>说明</h4>
                <p class="d-note">{{ cards[index].note }}</p>
              </div>

              <div class="d-act">
                <button class="u-btn u-btn--pri u-btn--sm d-start" @click.stop="start">开始引导</button>
                <button class="u-btn u-btn--sec u-btn--sm" @click.stop="collapse">收回</button>
              </div>
            </div>
          </template>
        </CardFan>
      </div>
    </section>

    <footer class="w-foot">
      <span>视觉参考 · 蓝调流光手牌</span>
      <span>所有数字均来自岗位库聚合，无画像时不显示匹配度</span>
    </footer>
  </div>
</template>

<style scoped>
.welcome {
  position: relative;
  display: flex;
  flex-direction: column;
  min-height: 100vh;
  padding: 22px 26px 26px;
  max-width: 1280px;
  margin: 0 auto;
}

/* 顶栏 */
.w-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex: none;
}
.w-brand {
  display: flex;
  align-items: center;
  gap: 9px;
  font-size: 15px;
  letter-spacing: -0.01em;
}
.w-mark {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  border-radius: 8px;
  color: #fff;
  font-size: 13px;
  font-weight: 700;
  background: conic-gradient(from 210deg, #2563eb, #60a5fa, #84cc16, #2563eb);
  box-shadow: 0 6px 16px -8px rgba(37, 99, 235, 0.7);
}
.w-right {
  display: flex;
  gap: 8px;
}

/* 主区 */
.w-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 780px;
  gap: 18px;
  align-items: center;
  flex: 1;
  margin-top: 10px;
}
.w-copy {
  max-width: 430px;
}
.w-title {
  margin: 14px 0 0;
  font-size: clamp(28px, 3vw, 40px);
  line-height: 1.22;
  letter-spacing: -0.028em;
  font-weight: 750;
  color: var(--ink);
}
.w-title em {
  font-style: normal;
  color: var(--acc);
}
.w-lede {
  margin: 14px 0 0;
  font-size: 13px;
  line-height: 2;
  color: var(--ink-2);
}
.w-stats {
  display: flex;
  gap: 26px;
  margin-top: 20px;
}
.w-stats b {
  display: block;
  font-size: 22px;
  font-weight: 600;
  letter-spacing: -0.02em;
  color: var(--ink);
}
.w-stats span {
  display: block;
  margin-top: 3px;
  font-size: 10px;
  color: var(--ink-3);
}
.w-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
  margin-top: 20px;
}
.w-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--c, var(--acc));
}
.w-keys {
  display: flex;
  gap: 6px;
  margin-top: 16px;
}
.w-keys span {
  font-family: var(--font-mono);
  font-size: 9.5px;
  color: var(--ink-3);
  border: 1px solid var(--line);
  border-radius: 6px;
  padding: 4px 7px;
  background: var(--surface);
}
.w-source {
  margin: 16px 0 0;
  font-size: 10.5px;
  line-height: 1.8;
  color: var(--ink-3);
}

/* 舞台 */
.w-stage {
  position: relative;
  min-width: 0;
}
.w-stagebar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  min-height: 26px;
  padding-right: 6px;
  margin-bottom: 2px;
}
.w-stage-state {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-family: var(--font-mono);
  font-size: 10.5px;
  letter-spacing: 0.03em;
  color: var(--ink-3);
}
.w-stage-state i {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: var(--acc);
  box-shadow: 0 0 10px rgba(37, 99, 235, 0.7);
}
.w-collapse {
  height: 26px;
  padding: 0 11px;
  border: 1px solid var(--line);
  border-radius: 7px;
  background: var(--surface);
  font-size: 10px;
  color: var(--ink-2);
  font-family: inherit;
  cursor: pointer;
}
.w-collapse:hover {
  color: var(--acc);
  border-color: rgba(37, 99, 235, 0.4);
}

/* 加载骨架 */
.w-skeleton {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  height: 470px;
}
.w-skeleton-card {
  width: 150px;
  height: 210px;
  border-radius: 14px;
  background: linear-gradient(100deg, var(--line-2) 30%, var(--surface) 50%, var(--line-2) 70%);
  background-size: 200% 100%;
  animation: shimmer 1.4s linear infinite;
}
.w-skeleton-card:nth-child(2) {
  transform: translateY(-16px);
}

/* 手牌面：按扑克牌的内框与角标排布 */
.f-hand {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  padding: 14px 13px 12px;
  transition: opacity 0.2s;
}
.f-ic {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 27px;
  height: 27px;
  border-radius: 8px;
  font-size: 12.5px;
  font-weight: 700;
  color: var(--c);
  background: color-mix(in srgb, var(--c) 12%, #fff);
  border: 1px solid color-mix(in srgb, var(--c) 24%, #fff);
}
.f-name {
  margin: 9px 0 0;
  font-size: 15px;
  font-weight: 700;
  line-height: 1.28;
  letter-spacing: -0.02em;
  color: var(--ink);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  word-break: break-word;
}
.f-idx {
  position: absolute;
  right: 13px;
  top: 12px;
  font-family: var(--font-mono);
  font-size: 7.5px;
  letter-spacing: 0.1em;
  color: var(--ink-3);
}
.f-idx--bl {
  top: auto;
  right: auto;
  left: 13px;
  bottom: 11px;
  transform: rotate(180deg);
  opacity: 0.75;
}
.f-ring {
  margin: 8px auto 0;
}
.f-big-index {
  margin: 12px auto 0;
  font-family: var(--font-mono);
  font-size: 40px;
  font-weight: 600;
  letter-spacing: -0.04em;
  color: color-mix(in srgb, var(--c) 70%, var(--ink));
}
.f-foot {
  margin-top: auto;
  padding-top: 4px;
}
.f-count {
  display: flex;
  align-items: baseline;
  gap: 4px;
}
.f-count b {
  font-size: 16px;
  font-weight: 600;
  letter-spacing: -0.03em;
  color: var(--ink);
}
.f-count small {
  font-size: 8px;
  color: var(--ink-3);
}
.f-count-label {
  margin-left: auto;
  font-size: 7.5px;
  letter-spacing: 0.06em;
  color: var(--ink-3);
}
.f-tags {
  display: flex;
  gap: 3px;
  margin-top: 6px;
  overflow: hidden;
}
.f-tags span {
  font-size: 7.5px;
  padding: 2px 5px;
  border-radius: 4px;
  background: var(--line-2);
  color: var(--ink-2);
  white-space: nowrap;
}
.f-peek {
  margin: 6px 0 0;
  font-family: var(--font-mono);
  font-size: 8px;
  color: var(--acc);
  opacity: 0;
  transform: translateY(3px);
  transition: opacity 0.2s, transform 0.2s;
}
/* 插槽内容的作用域在父组件，跨组件选择器必须用 :deep() */
:deep(.fan-card:hover .f-peek) {
  opacity: 1;
  transform: none;
}

/* 档案面 */
.f-doc {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  padding: 16px 16px 12px;
  opacity: 0;
  pointer-events: none;
  transform: translateY(8px);
  transition: opacity 0.18s, transform 0.34s var(--ease);
}
/* 抽牌后的档案面：同样需要跨组件选择器 */
:deep(.fan-card.is-drawn .f-doc) {
  opacity: 1;
  pointer-events: auto;
  transform: none;
  transition-delay: 0.1s;
}
:deep(.fan-card.is-drawn .f-hand) {
  opacity: 0;
}
.d-head {
  display: flex;
  align-items: flex-start;
  gap: 10px;
}
.d-titles {
  min-width: 0;
}
.d-titles h3 {
  margin: 0;
  font-size: 18px;
  font-weight: 750;
  letter-spacing: -0.025em;
  color: var(--ink);
}
.d-sub {
  display: block;
  margin-top: 3px;
  font-size: 9.5px;
  color: var(--ink-3);
  font-family: var(--font-mono);
}
.d-rank {
  margin-left: auto;
  font-family: var(--font-mono);
  font-size: 8px;
  letter-spacing: 0.1em;
  color: var(--ink-3);
  white-space: nowrap;
  padding-top: 2px;
}
.d-kpis {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 6px;
  margin-top: 10px;
  padding: 8px 0;
  border-top: 1px solid var(--line-2);
  border-bottom: 1px solid var(--line-2);
}
.d-kpis b {
  display: block;
  font-family: var(--font-mono);
  font-size: 12px;
  font-weight: 600;
  letter-spacing: -0.02em;
  color: var(--ink);
}
.d-kpis span {
  display: block;
  margin-top: 2px;
  font-size: 8px;
  color: var(--ink-3);
}
.d-sec {
  margin-top: 9px;
}
.d-sec h4 {
  margin: 0 0 5px;
  font-family: var(--font-mono);
  font-size: 8px;
  font-weight: 500;
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--ink-3);
}
.d-row {
  display: grid;
  grid-template-columns: 48px 1fr 20px;
  align-items: center;
  gap: 7px;
  margin-top: 5px;
  font-size: 8.5px;
  color: var(--ink-2);
}
.d-bar {
  height: 3px;
  border-radius: 2px;
  background: var(--line-2);
  overflow: hidden;
}
.d-bar i {
  display: block;
  height: 100%;
  border-radius: 2px;
  background: var(--c);
  transform: scaleX(0);
  transform-origin: left center;
  transition: transform 0.5s var(--ease);
}
:deep(.fan-card.is-drawn .d-bar i) {
  transform: scaleX(1);
}
.d-row b {
  font-size: 8.5px;
  text-align: right;
  font-weight: 600;
  color: var(--ink);
}
.d-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}
.d-tags span {
  font-size: 8.5px;
  padding: 3px 7px;
  border-radius: 999px;
  background: rgba(37, 99, 235, 0.06);
  border: 1px solid rgba(37, 99, 235, 0.12);
  color: #31527f;
}
.d-note {
  margin: 0;
  font-size: 9.5px;
  line-height: 1.7;
  color: var(--ink-2);
}
.d-act {
  display: flex;
  gap: 6px;
  margin-top: auto;
  padding-top: 10px;
}
.d-start {
  flex: 1;
}

/* 页脚 */
.w-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-top: 18px;
  padding-top: 14px;
  border-top: 1px solid var(--line);
  font-size: 10px;
  color: var(--ink-3);
}

@media (max-width: 1180px) {
  .w-grid {
    grid-template-columns: 1fr;
    gap: 8px;
  }
  .w-copy {
    max-width: 100%;
  }
}
@media (max-width: 760px) {
  .welcome {
    padding: 16px 14px 22px;
  }
  .w-title {
    font-size: 26px;
  }
  .w-stats {
    gap: 18px;
  }
  .w-foot {
    flex-direction: column;
    align-items: flex-start;
    gap: 4px;
  }
}
</style>
