<script setup lang="ts">
/**
 * 对话里的可视化载荷（C1）：表格直接渲染，chart 用 ECharts option 渲染。
 * 契约见后端 `app/core/chat/viz.py`：kind=radar|bar|line|pie|table。
 */
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as echarts from 'echarts/core'
import { BarChart, LineChart, PieChart, RadarChart } from 'echarts/charts'
import {
  GridComponent,
  LegendComponent,
  TitleComponent,
  TooltipComponent,
  RadarComponent,
} from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'

echarts.use([
  BarChart,
  LineChart,
  PieChart,
  RadarChart,
  GridComponent,
  LegendComponent,
  TitleComponent,
  TooltipComponent,
  RadarComponent,
  CanvasRenderer,
])

interface VizPayload {
  kind: string
  title?: string | null
  option?: Record<string, any> | null
  columns?: string[] | null
  rows?: unknown[][] | null
}

const props = defineProps<{ viz: VizPayload }>()

const chartRef = ref<HTMLElement>()
let chart: echarts.ECharts | null = null

const isTable = () => props.viz.kind === 'table' || Array.isArray(props.viz.columns)

function render(): void {
  if (isTable() || !props.viz.option) return
  if (!chartRef.value) return
  if (!chart) chart = echarts.init(chartRef.value)
  chart.setOption(props.viz.option as echarts.EChartsCoreOption, true)
  chart.resize()
}

onMounted(async () => {
  await nextTick()
  render()
})

watch(() => props.viz, async () => {
  await nextTick()
  render()
}, { deep: true })

onBeforeUnmount(() => {
  chart?.dispose()
  chart = null
})
</script>

<template>
  <figure class="chat-viz">
    <figcaption v-if="viz.title" class="viz-title">{{ viz.title }}</figcaption>

    <div v-if="isTable()" class="viz-table-wrap">
      <table class="viz-table">
        <thead v-if="viz.columns?.length">
          <tr><th v-for="col in viz.columns" :key="col">{{ col }}</th></tr>
        </thead>
        <tbody>
          <tr v-for="(row, ri) in viz.rows ?? []" :key="ri">
            <td v-for="(cell, ci) in row" :key="ci">{{ cell }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <div v-else ref="chartRef" class="viz-chart" />
  </figure>
</template>

<style scoped>
.chat-viz {
  margin: 10px 0 0;
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface-2);
}
.viz-title {
  margin-bottom: 6px;
  font-size: 10.5px;
  font-weight: 600;
  color: var(--ink-2);
}
.viz-chart {
  width: 100%;
  height: 220px;
}
.viz-table-wrap {
  max-width: 100%;
  overflow-x: auto;
}
.viz-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 10.5px;
}
.viz-table th,
.viz-table td {
  padding: 6px 8px;
  border-bottom: 1px solid var(--line-2);
  text-align: left;
  white-space: nowrap;
}
.viz-table th {
  font-weight: 600;
  color: var(--ink-3);
}
.viz-table td {
  color: var(--ink-2);
}
</style>
