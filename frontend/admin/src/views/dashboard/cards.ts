/**
 * 仪表盘卡片元数据与图表配置（P1-6）
 *
 * 设计意图（**可升级结构**）：
 * - 布局、显隐、栅格宽（`span`）全部集中在 `DASHBOARD_LAYOUT`，`Dashboard.vue` 只做装配；
 * - 图表 option 由纯函数生成（吃数据、吐配置），便于单测与复用；
 * - 将来升级到「自由拖拽」（gridstack + localStorage）只需替换 `Dashboard.vue` 的栅格外壳，
 *   **卡片组件与图表逻辑零重写**；`span` / `visible` 就是为此预留的字段。
 */
import type { EChartsCoreOption } from 'echarts/core'

// ── 卡片元数据 ──────────────────────────────────────────────────────────────

export type DashboardCardType = 'kpi' | 'chart' | 'health' | 'recent-import'

export interface DashboardCardMeta {
  id: string
  type: DashboardCardType
  title: string
  /** 24 栅格宽（4 = 六分之一，12 = 半行） */
  span: number
  visible: boolean
}

export interface KpiMeta {
  key: string
  label: string
  color: string
}

export const KPI_CARDS: KpiMeta[] = [
  { key: 'total_users', label: '用户总数', color: 'blue' },
  { key: 'total_resumes', label: '简历总数', color: 'green' },
  { key: 'total_job_profiles', label: '岗位画像', color: 'orange' },
  { key: 'total_matches', label: '已匹配快照', color: 'purple' },
  { key: 'total_reports', label: '报告数量', color: 'cyan' },
  { key: 'total_chat_sessions', label: '对话会话', color: 'pink' },
]

export const DASHBOARD_LAYOUT: DashboardCardMeta[] = [
  ...KPI_CARDS.map<DashboardCardMeta>((kpi) => ({
    id: `kpi-${kpi.key}`,
    type: 'kpi',
    title: kpi.label,
    span: 4,
    visible: true,
  })),
  { id: 'chart-user-growth', type: 'chart', title: '用户增长趋势（近 30 天）', span: 12, visible: true },
  { id: 'chart-job-categories', type: 'chart', title: '岗位行业分布（Top 10）', span: 12, visible: true },
  { id: 'chart-import-status', type: 'chart', title: '导入任务状态', span: 12, visible: true },
  { id: 'chart-snapshot-progress', type: 'chart', title: '快照匹配进度', span: 12, visible: true },
  { id: 'health', type: 'health', title: '系统健康', span: 12, visible: true },
  { id: 'recent-import', type: 'recent-import', title: '最近导入', span: 12, visible: true },
]

// ── 数据类型 ────────────────────────────────────────────────────────────────

export interface UserGrowthPoint {
  date: string
  count: number
}

export interface CategoryPoint {
  category: string
  count: number
}

export interface ImportOverviewData {
  total_jobs: number
  pending: number
  processing: number
  /** 切片闸门暂停中（等管理员确认继续下一片）—— #32 补上的桶 */
  awaiting_confirmation: number
  completed: number
  failed: number
  total_rows: number
  success_rows: number
  error_rows: number
  last_import_at: string | null
}

export interface SnapshotStatsData {
  total_snapshots: number
  matched_snapshots: number
  pending_snapshots: number
}

// ── 主题常量（与 admin 现有配色一致）────────────────────────────────────────

export const CHART_COLORS = {
  primary: '#3b82f6',
  success: '#12b76a',
  warning: '#f5a524',
  danger: '#ef4444',
  muted: '#cbd5e1',
  axis: '#8a96aa',
  split: '#eef2f8',
}

const axisLabel = { color: CHART_COLORS.axis, fontSize: 11 }

// ── 图表 option 生成器（纯函数）─────────────────────────────────────────────

export function userGrowthOption(rows: UserGrowthPoint[]): EChartsCoreOption {
  return {
    tooltip: { trigger: 'axis' },
    grid: { left: 44, right: 16, top: 20, bottom: 26 },
    xAxis: {
      type: 'category',
      boundaryGap: false,
      data: rows.map((row) => row.date),
      axisLabel,
    },
    yAxis: {
      type: 'value',
      minInterval: 1,
      axisLabel,
      splitLine: { lineStyle: { color: CHART_COLORS.split } },
    },
    series: [
      {
        type: 'line',
        smooth: true,
        symbolSize: 6,
        data: rows.map((row) => row.count),
        itemStyle: { color: CHART_COLORS.primary },
        areaStyle: { opacity: 0.12 },
      },
    ],
  }
}

export function jobCategoryOption(rows: CategoryPoint[]): EChartsCoreOption {
  const top = [...rows].sort((a, b) => b.count - a.count).slice(0, 10).reverse()
  return {
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    grid: { left: 96, right: 24, top: 12, bottom: 24 },
    xAxis: {
      type: 'value',
      minInterval: 1,
      axisLabel,
      splitLine: { lineStyle: { color: CHART_COLORS.split } },
    },
    yAxis: { type: 'category', data: top.map((row) => row.category), axisLabel },
    series: [
      {
        type: 'bar',
        barWidth: 12,
        data: top.map((row) => row.count),
        itemStyle: { color: CHART_COLORS.primary, borderRadius: [0, 4, 4, 0] },
      },
    ],
  }
}

export function importStatusOption(data: ImportOverviewData): EChartsCoreOption {
  // ⚠️ 这四项 + 「待确认」必须覆盖后端 `import_job.IMPORT_STATUSES` 的全部状态，
  // 否则饼图之和会小于 `total_jobs`（#32 就是漏了「待确认」导致总数对不上）。
  const items = [
    { name: '成功', value: data.completed, color: CHART_COLORS.success },
    { name: '失败', value: data.failed, color: CHART_COLORS.danger },
    { name: '待确认', value: data.awaiting_confirmation, color: CHART_COLORS.primary },
    { name: '处理中', value: data.processing, color: CHART_COLORS.warning },
    { name: '待处理', value: data.pending, color: CHART_COLORS.axis },
  ].filter((item) => item.value > 0)

  return {
    tooltip: { trigger: 'item' },
    legend: { bottom: 0, textStyle: axisLabel },
    series: [
      {
        type: 'pie',
        radius: ['46%', '68%'],
        center: ['50%', '44%'],
        label: { show: false },
        data: items.map((item) => ({
          name: item.name,
          value: item.value,
          itemStyle: { color: item.color },
        })),
      },
    ],
  }
}

export function snapshotProgressOption(data: SnapshotStatsData): EChartsCoreOption {
  // 单行堆叠条形在 280px 高度里只剩一根横条、几乎读不出比例，
  // 改成环形 + 中心百分比：一眼看到「匹配到几成」，图例给出两个绝对数。
  const total = data.matched_snapshots + data.pending_snapshots
  const pct = total > 0 ? Math.round((data.matched_snapshots / total) * 100) : 0

  return {
    tooltip: { trigger: 'item' },
    title: {
      text: `${pct}%`,
      subtext: '已匹配',
      left: 'center',
      top: '32%',
      textStyle: { fontSize: 22, fontWeight: 600, color: '#0f172a' },
      subtextStyle: { fontSize: 11, color: CHART_COLORS.axis },
    },
    legend: { bottom: 0, textStyle: axisLabel },
    series: [
      {
        type: 'pie',
        radius: ['54%', '72%'],
        center: ['50%', '42%'],
        label: { show: false },
        data: [
          {
            name: '已匹配',
            value: data.matched_snapshots,
            itemStyle: { color: CHART_COLORS.success },
          },
          {
            name: '待匹配',
            value: data.pending_snapshots,
            itemStyle: { color: CHART_COLORS.muted },
          },
        ],
      },
    ],
  }
}
