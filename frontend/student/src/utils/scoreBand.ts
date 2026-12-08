/**
 * 分数色阶统一（B34）：分数徽章与维度条共用一套阈值与颜色。
 * - high ≥ 0.8 / mid ≥ 0.6 / low ≥ 0.4 / bad < 0.4
 * 颜色统一走设计令牌（--ok / --acc / --warn / --danger），换肤自动跟随。
 */
export type ScoreBand = 'high' | 'mid' | 'low' | 'bad'

export const BAND_TEXT: Record<ScoreBand, string> = {
  high: 'var(--ok)',
  mid: 'var(--acc)',
  low: 'var(--warn)',
  bad: 'var(--danger)',
}

export const BAND_BG: Record<ScoreBand, string> = {
  high: 'rgba(18, 183, 106, 0.12)',
  mid: 'var(--acc-soft)',
  low: 'rgba(245, 158, 11, 0.14)',
  bad: 'rgba(239, 68, 68, 0.12)',
}

export function scoreBand(ratio: number): ScoreBand {
  if (ratio >= 0.8) return 'high'
  if (ratio >= 0.6) return 'mid'
  if (ratio >= 0.4) return 'low'
  return 'bad'
}
