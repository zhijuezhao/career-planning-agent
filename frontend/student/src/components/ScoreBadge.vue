<script setup lang="ts">
/**
 * 分数徽章组件
 * 展示匹配分数，根据分数自动变色
 */
import { computed } from 'vue'
import { BAND_BG, BAND_TEXT, scoreBand } from '@/utils/scoreBand'

const props = defineProps<{
  score: number  // 0-100
  size?: 'small' | 'medium' | 'large'
  showLabel?: boolean
}>()

const scoreStyle = computed(() => {
  const ratio = Math.min(1, Math.max(0, props.score / 100))
  const band = scoreBand(ratio)
  return { bg: BAND_BG[band], color: BAND_TEXT[band] }
})

const sizeMap = {
  small: { width: '36px', height: '36px', font: '12px' },
  medium: { width: '44px', height: '44px', font: '14px' },
  large: { width: '56px', height: '56px', font: '18px' },
}

const currentSize = computed(() => sizeMap[props.size || 'medium'])
</script>

<template>
  <div class="score-badge" :style="{
    width: currentSize.width,
    height: currentSize.height,
    fontSize: currentSize.font,
    background: scoreStyle.bg,
    color: scoreStyle.color,
  }">
    {{ score }}<span v-if="showLabel" class="badge-percent">%</span>
  </div>
</template>

<style scoped>
.score-badge {
  border-radius: var(--radius-sm);
  display: flex;
  align-items: center;
  justify-content: center;
  font-weight: 700;
  flex-shrink: 0;
}
.badge-percent {
  font-size: 0.7em;
  margin-left: 1px;
}
</style>
