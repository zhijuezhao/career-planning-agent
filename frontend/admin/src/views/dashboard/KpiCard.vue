<script setup lang="ts">
/**
 * KPI 卡：标签在上、数字在下，左侧一枚统一色点（口径不靠颜色区分，
 * 避免六张卡六种颜色像随机配色；颜色只留给「有语义」的图表）。
 */
defineProps<{
  label: string
  value: number
  color?: string
}>()
</script>

<template>
  <div class="kpi-card">
    <div class="kpi-label">
      <i class="kpi-dot" />
      {{ label }}
    </div>
    <div class="kpi-value">{{ value ?? 0 }}</div>
  </div>
</template>

<style scoped>
.kpi-card {
  position: relative;
  background: #fff;
  border: 1px solid var(--line-2, #eef2f8);
  border-radius: var(--r-lg, 12px);
  padding: 13px 16px 14px;
  height: 100%;
  box-sizing: border-box;
  box-shadow: var(--sh);
  transition: box-shadow 0.18s ease, border-color 0.18s ease;
}

.kpi-card:hover {
  border-color: #dbe4f3;
  box-shadow: var(--sh-hover);
}

.kpi-label {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: #7d899e;
}

.kpi-dot {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: var(--acc, #2563eb);
}

.kpi-value {
  margin-top: 7px;
  font-size: 24px;
  font-weight: 620;
  letter-spacing: -0.02em;
  color: var(--ink, #0f172a);
  line-height: 1.15;
  font-variant-numeric: tabular-nums;
}
</style>
