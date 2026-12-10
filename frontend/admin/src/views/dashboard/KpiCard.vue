<script setup lang="ts">
/** KPI 卡（P1-6）：一个数字 + 一个标签 + 一处配色点缀 */
defineProps<{
  label: string
  value: number
  color: string
}>()
</script>

<template>
  <div class="kpi-card" :class="`tone-${color}`">
    <div class="kpi-value">{{ value ?? 0 }}</div>
    <div class="kpi-label">{{ label }}</div>
  </div>
</template>

<style scoped>
/* 与 theme.css 的蓝图令牌一致：白卡 + 左侧 2px 强调条，不用彩色描边抢注意力 */
.kpi-card {
  position: relative;
  background: var(--paper, #fff);
  border: 1px solid var(--line, #dce4f1);
  border-radius: var(--r-lg, 14px);
  padding: 16px 18px 14px 20px;
  height: 100%;
  box-sizing: border-box;
  overflow: hidden;
  box-shadow: var(--sh);
  transition: box-shadow 0.2s ease, transform 0.2s ease;
}

.kpi-card::before {
  content: '';
  position: absolute;
  left: 0;
  top: 14px;
  bottom: 14px;
  width: 3px;
  border-radius: 0 3px 3px 0;
  background: var(--acc, #2563eb);
}

.kpi-card:hover {
  box-shadow: var(--sh-hover);
  transform: translateY(-1px);
}

.kpi-value {
  font-size: 26px;
  font-weight: 650;
  letter-spacing: -0.02em;
  color: var(--ink, #0b1220);
  line-height: 1.2;
  font-variant-numeric: tabular-nums;
}

.kpi-label {
  margin-top: 6px;
  font-size: 12.5px;
  color: var(--ink-3, #8c99af);
}

.kpi-card.tone-blue::before { background: #2563eb; }
.kpi-card.tone-green::before { background: #12b76a; }
.kpi-card.tone-orange::before { background: #f59e0b; }
.kpi-card.tone-purple::before { background: #7c3aed; }
.kpi-card.tone-cyan::before { background: #0ea5e9; }
.kpi-card.tone-pink::before { background: #ec4899; }
</style>
