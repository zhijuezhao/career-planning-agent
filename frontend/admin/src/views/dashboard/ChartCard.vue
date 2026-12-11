<script setup lang="ts">
/**
 * 图表卡（P1-6）：标题 + ECharts。
 *
 * 无数据时画一个**撑满卡片的虚线占位框**（居中图标 + 文案），
 * 而不是留一片 280px 的大白块 —— 同一行的卡片高度天然对齐，
 * 空态看起来是「有意为之的空」，不是「渲染坏了」。
 */
import type { EChartsCoreOption } from 'echarts/core'
// 直接引文件（不走 '@/components' barrel）：让 echarts 只进仪表盘 chunk，
// 不被其它页面共享加载，详见 components/index.ts 的说明。
import EChart from '@/components/EChart.vue'

withDefaults(
  defineProps<{
    title: string
    option: EChartsCoreOption
    empty?: boolean
    loading?: boolean
    height?: string
    emptyText?: string
  }>(),
  {
    empty: false,
    loading: false,
    height: '280px',
    emptyText: '暂无数据',
  },
)
</script>

<template>
  <el-card class="chart-card" :class="{ 'is-empty': empty }" v-loading="loading">
    <template #header>
      <span class="card-title">{{ title }}</span>
    </template>

    <div v-if="empty" class="empty-box">
      <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true">
        <path
          d="M4 19V9m5 10V5m5 14v-6m5 6V11"
          fill="none"
          stroke="currentColor"
          stroke-width="1.5"
          stroke-linecap="round"
          opacity="0.7"
        />
      </svg>
      <span>{{ emptyText }}</span>
    </div>

    <EChart v-else :option="option" :height="height" />
  </el-card>
</template>

<style scoped>
.chart-card {
  border-radius: 12px;
  border: 1px solid var(--line-2, #eef2f8);
  height: 100%;
  box-sizing: border-box;
  box-shadow: var(--sh);
  display: flex;
  flex-direction: column;
}

.chart-card :deep(.el-card__body) {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-height: 0;
}

.card-title {
  font-size: 13px;
  font-weight: 600;
  letter-spacing: -0.01em;
  color: var(--ink, #0f172a);
}

.empty-box {
  flex: 1;
  min-height: 200px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  border: 1px dashed var(--line, #e3e9f2);
  border-radius: 10px;
  background: #fbfcfe;
  font-size: 12.5px;
  color: var(--ink-3, #8792a8);
}
</style>
