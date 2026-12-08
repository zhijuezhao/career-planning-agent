<script setup lang="ts">
/**
 * 雷达图组件（ECharts）
 * - 容器常驻：数据为 null 时只覆盖空态，**不销毁 DOM**，否则实例会指向游离节点
 * - 生命周期：nextTick 初始化 / onBeforeUnmount 停 ResizeObserver + dispose
 * - 颜色读 `--acc` 令牌，换肤自动跟随
 * - 可选 `compare`：叠一条虚线多边形（岗位要求等），无数据时**不画**，避免编造对标
 * - `select` 事件：点击某个顶点，供证据链联动
 */
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useResizeObserver } from '@vueuse/core'
import * as echarts from 'echarts/core'
import { RadarChart } from 'echarts/charts'
import { CanvasRenderer } from 'echarts/renderers'
import { TooltipComponent, LegendComponent } from 'echarts/components'

echarts.use([RadarChart, CanvasRenderer, TooltipComponent, LegendComponent])

interface RadarData {
  indicators: { name: string; max: number }[]
  values: number[]
  total_score?: number | null
}

interface RadarCompare {
  name: string
  values: number[]
}

const props = defineProps<{
  data: RadarData | null
  /** 叠一条虚线对照多边形（长度必须与 indicators 一致） */
  compare?: RadarCompare | null
  height?: string
}>()

const emit = defineEmits<{
  (e: 'select', index: number): void
}>()

const chartRef = ref<HTMLElement>()
let chartInstance: echarts.ECharts | null = null

const stopResize = useResizeObserver(chartRef, () => chartInstance?.resize())

function accent(): string {
  const value = getComputedStyle(document.documentElement).getPropertyValue('--acc').trim()
  return value || '#2563eb'
}

function ensureChart(): echarts.ECharts | null {
  if (!chartRef.value) return null
  if (!chartInstance) {
    chartInstance = echarts.init(chartRef.value)
    chartInstance.on('click', (params: { dataIndex?: number }) => {
      if (typeof params?.dataIndex === 'number') emit('select', params.dataIndex)
    })
  }
  return chartInstance
}

function render(): void {
  if (!props.data) {
    chartInstance?.clear()
    return
  }
  const chart = ensureChart()
  if (!chart) return
  const color = accent()
  const indicators = props.data.indicators
  const values = props.data.values
  const canCompare =
    !!props.compare &&
    Array.isArray(props.compare.values) &&
    props.compare.values.length === indicators.length

  const seriesData: Record<string, unknown>[] = [
    {
      name: '你的评分',
      value: values,
      areaStyle: { color: 'rgba(37, 99, 235, 0.15)' },
      lineStyle: { color, width: 2 },
      itemStyle: { color },
      symbol: 'circle',
      symbolSize: 6,
    },
  ]
  if (canCompare && props.compare) {
    seriesData.push({
      name: props.compare.name,
      value: props.compare.values,
      areaStyle: { color: 'rgba(140, 153, 175, 0.06)' },
      lineStyle: { color: '#8c99af', width: 1.2, type: 'dashed' },
      itemStyle: { color: '#8c99af' },
      symbol: 'none',
    })
  }

  chart.setOption(
    {
      legend: canCompare
        ? { bottom: 0, icon: 'roundRect', itemWidth: 10, itemHeight: 3, textStyle: { fontSize: 10, color: '#8c99af' } }
        : { show: false },
      radar: {
        indicator: indicators,
        shape: 'polygon',
        splitNumber: 4,
        axisName: { color: '#42506b', fontSize: 11 },
        splitLine: { lineStyle: { color: '#e6eaf2' } },
        splitArea: { show: false },
        axisLine: { lineStyle: { color: '#e6eaf2' } },
      },
      series: [{ type: 'radar', data: seriesData }],
      tooltip: { trigger: 'item' },
    },
    true,
  )
}

onMounted(async () => {
  await nextTick()
  render()
})

watch(
  () => [props.data, props.compare],
  async () => {
    await nextTick()
    render()
  },
  { deep: true },
)

watch(
  () => props.height,
  async () => {
    await nextTick()
    chartInstance?.resize()
  },
)

onBeforeUnmount(() => {
  stopResize.stop()
  chartInstance?.dispose()
  chartInstance = null
})
</script>

<template>
  <div class="radar-chart-container">
    <div ref="chartRef" class="radar-chart" :style="{ height: height || '280px' }"></div>
    <div v-if="!data" class="radar-empty">
      <p>暂无雷达图数据</p>
    </div>
  </div>
</template>

<style scoped>
.radar-chart-container {
  position: relative;
  width: 100%;
}
.radar-chart {
  width: 100%;
}
.radar-empty {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--surface);
  color: var(--ink-3);
  font-size: 13px;
}
</style>
