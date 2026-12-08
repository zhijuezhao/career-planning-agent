<script setup lang="ts">
/**
 * 环形仪表
 * - `value` 为 0–100 的百分比；`null` 显示「—」而不是 0（数据缺失 ≠ 零）
 * - 颜色默认读 `--c`（由卡片逐卡传入），可显式覆盖
 */
import { computed } from 'vue'

const props = withDefaults(
  defineProps<{
    value: number | null
    label?: string
    unit?: string
    size?: number
    color?: string
    strokeWidth?: number
  }>(),
  { label: '', unit: '', size: 92, color: '', strokeWidth: 6 },
)

const RADIUS = 42
const CIRCUMFERENCE = 2 * Math.PI * RADIUS

const safeValue = computed(() => {
  if (props.value == null || !Number.isFinite(props.value)) return null
  return Math.min(100, Math.max(0, props.value))
})

const dashOffset = computed(() =>
  safeValue.value == null ? CIRCUMFERENCE : CIRCUMFERENCE * (1 - safeValue.value / 100),
)

const stroke = computed(() => props.color || 'var(--c, var(--acc))')
</script>

<template>
  <div class="ring-gauge" :style="{ width: `${size}px`, height: `${size}px` }">
    <svg viewBox="0 0 100 100" aria-hidden="true">
      <circle class="ring-bg" cx="50" cy="50" :r="RADIUS" :stroke-width="strokeWidth" />
      <circle
        class="ring-fg"
        cx="50"
        cy="50"
        :r="RADIUS"
        :stroke-width="strokeWidth"
        :stroke="stroke"
        :stroke-dasharray="CIRCUMFERENCE.toFixed(1)"
        :stroke-dashoffset="dashOffset.toFixed(1)"
      />
    </svg>
    <div class="ring-text">
      <b v-if="safeValue != null">{{ Math.round(safeValue) }}<i v-if="unit">{{ unit }}</i></b>
      <b v-else class="ring-na">—</b>
      <span v-if="label">{{ label }}</span>
    </div>
  </div>
</template>

<style scoped>
.ring-gauge {
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: none;
}
svg {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  transform: rotate(-90deg);
}
.ring-bg {
  fill: none;
  stroke: rgba(15, 23, 42, 0.07);
}
.ring-fg {
  fill: none;
  stroke-linecap: round;
  transition: stroke-dashoffset 0.6s var(--ease);
}
.ring-text {
  position: relative;
  z-index: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  line-height: 1;
}
.ring-text b {
  font-family: var(--font-mono);
  font-size: 17px;
  font-weight: 600;
  letter-spacing: -0.03em;
  color: var(--ink);
}
.ring-text b i {
  font-style: normal;
  font-size: 8px;
  color: var(--ink-3);
  margin-left: 1px;
}
.ring-text .ring-na {
  color: var(--ink-3);
}
.ring-text span {
  margin-top: 3px;
  font-size: 8px;
  letter-spacing: 0.06em;
  color: var(--ink-3);
}
</style>
