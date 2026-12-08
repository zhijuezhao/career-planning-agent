<script setup lang="ts">
/**
 * 扇形手牌（参考 detail-4-cards-fan）：把 N 张牌摊成弧线，悬停立牌、点击抽到桌面。
 * - 受控组件：`selected` 由父级持有（-1 = 未抽取），仅上抛 `select` / `collapse`
 * - 面与档案由父级用 `#face` / `#dossier` 插槽提供，本组件只负责几何与动效
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

const props = withDefaults(
  defineProps<{
    count: number
    selected?: number
    /** 每张牌的主色（CSS 颜色），长度可少于 count */
    colors?: string[]
  }>(),
  { selected: -1, colors: () => [] },
)

const emit = defineEmits<{
  (e: 'select', index: number): void
  (e: 'collapse'): void
}>()

const HAND_W = 164
const HAND_H = 230
const DOC_W = 340
const DOC_H = 368
const DOC_X = 210
const DOC_Y = 4
const CX = 400
const PIVOT_R = 1200
/** 扇形更紧凑：角度小、间距小 → 相邻牌压住约一半，抽牌时反差更大 */
const ANGLE = 3.8
const SPREAD_X = 24
const CY_IDLE = 1630
const CY_DRAWN = 1790
/** 抽牌后剩余手牌略微缩小，保证不被视口裁掉 */
const DRAWN_REST_SCALE = 0.9

const hover = ref(-1)
const stageEl = ref<HTMLElement | null>(null)

const indices = computed(() => Array.from({ length: Math.max(0, props.count) }, (_, i) => i))

/** 未悬停时的牌中心（局部坐标）：悬停判定用固定几何，避免"牌抬起→指针落空→复位→再抬起"的抖动 */
function idleCenter(i: number): { x: number; y: number } | null {
  const pool = indices.value.filter((k) => k !== props.selected)
  const idx = pool.indexOf(i)
  if (idx < 0) return null
  const mid = (pool.length - 1) / 2
  const cy = props.selected < 0 ? CY_IDLE : CY_DRAWN
  const th = (idx - mid) * ANGLE
  const bx = CX + PIVOT_R * Math.sin((th * Math.PI) / 180)
  const by = cy - PIVOT_R * Math.cos((th * Math.PI) / 180)
  return { x: bx, y: by - HAND_H / 2 }
}

/**
 * 悬停由舞台层统一计算（指针到最近牌中心的距离）。
 * 之前用每张牌的 mouseenter/mouseleave：牌被抬起后指针离开牌面 → hover 清空 → 牌落回
 * → 再次命中 → 边界处高频抽搐。改成"舞台指针 → 静态中心最近的牌"后不再自反馈。
 */
function onStageMove(e: PointerEvent): void {
  if (props.selected >= 0) {
    hover.value = -1
    return
  }
  const stage = stageEl.value
  if (!stage) return
  const rect = stage.getBoundingClientRect()
  const scale = rect.width / 760 || 1
  const px = (e.clientX - rect.left) / scale
  const py = (e.clientY - rect.top) / scale

  let best = -1
  let bestDistance = Number.POSITIVE_INFINITY
  for (const i of indices.value) {
    const center = idleCenter(i)
    if (!center) continue
    const distance = Math.hypot(px - center.x, py - center.y)
    if (distance < bestDistance) {
      bestDistance = distance
      best = i
    }
  }
  // 距离阈值：避免指针在空白区也选中边缘牌
  const next = bestDistance <= HAND_H * 0.66 ? best : -1
  if (next !== hover.value) hover.value = next
}

function onStageLeave(): void {
  hover.value = -1
}

/** 兜底：指针移到舞台外（顶栏/文字区）时清悬停，避免牌保持抬起状态 */
function onDocumentPointerMove(event: PointerEvent): void {
  const stage = stageEl.value
  if (!stage || hover.value < 0) return
  const target = event.target
  if (target instanceof Node && !stage.contains(target)) hover.value = -1
}

onMounted(() => {
  document.addEventListener('pointermove', onDocumentPointerMove, { passive: true })
})

onBeforeUnmount(() => {
  document.removeEventListener('pointermove', onDocumentPointerMove)
})

interface Geom {
  x: number
  y: number
  w: number
  h: number
  rot: number
  sc: number
  z: number
  drawn?: boolean
  hot?: boolean
}

function geom(i: number): Geom {
  if (i === props.selected) {
    return { x: DOC_X, y: DOC_Y, w: DOC_W, h: DOC_H, rot: 0, sc: 1, z: 600, drawn: true }
  }
  const pool = indices.value.filter((k) => k !== props.selected)
  const idx = pool.indexOf(i)
  if (idx < 0) return { x: 0, y: 0, w: HAND_W, h: HAND_H, rot: 0, sc: 1, z: 1 }
  const mid = (pool.length - 1) / 2
  const cy = props.selected < 0 ? CY_IDLE : CY_DRAWN
  const th = (idx - mid) * ANGLE
  let off = 0
  let raise = 0

  if (hover.value >= 0 && hover.value !== props.selected) {
    const hi = pool.indexOf(hover.value)
    if (idx === hi) {
      const th0 = (idx - mid) * ANGLE
      const bx = CX + PIVOT_R * Math.sin((th0 * Math.PI) / 180)
      return {
        x: bx - HAND_W / 2,
        y: cy - PIVOT_R - HAND_H - 92,
        w: HAND_W,
        h: HAND_H,
        rot: 0,
        sc: 1.08,
        z: 520,
        hot: true,
      }
    }
    const near = Math.abs(idx - hi)
    const k = near === 1 ? 1 : near === 2 ? 0.6 : 0.25
    const dir = idx < hi ? -1 : 1
    off += dir * SPREAD_X * k
    raise = 22
  }

  const bx = CX + PIVOT_R * Math.sin((th * Math.PI) / 180) + off
  const by = cy - PIVOT_R * Math.cos((th * Math.PI) / 180)
  return {
    x: bx - HAND_W / 2,
    y: by - HAND_H - raise,
    w: HAND_W,
    h: HAND_H,
    rot: th,
    sc: props.selected >= 0 ? DRAWN_REST_SCALE : 1,
    z: 100 + idx,
  }
}

function cardStyle(i: number): Record<string, string> {
  const g = geom(i)
  return {
    width: `${g.w}px`,
    height: `${g.h}px`,
    zIndex: String(g.z),
    transform: `translate3d(${g.x.toFixed(1)}px, ${g.y.toFixed(1)}px, 0) rotate(${g.rot.toFixed(2)}deg) scale(${g.sc})`,
    '--c': props.colors[i] ?? 'var(--acc)',
  }
}

function onSelect(i: number): void {
  if (i === props.selected) {
    emit('collapse')
    return
  }
  hover.value = -1
  emit('select', i)
}
function onKeydown(event: KeyboardEvent, i: number): void {
  if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault()
    onSelect(i)
  }
  if (event.key === 'Escape') emit('collapse')
}
</script>

<template>
  <div
    ref="stageEl"
    class="fan-stage"
    :class="{ 'is-drawn': selected >= 0 }"
    @pointermove="onStageMove"
    @pointerleave="onStageLeave"
  >
    <div
      v-for="i in indices"
      :key="i"
      class="fan-card"
      :class="{ 'is-drawn': i === selected, 'is-hot': geom(i).hot, 'is-dim': selected >= 0 && i !== selected }"
      :style="cardStyle(i)"
      role="button"
      tabindex="0"
      :aria-expanded="i === selected"
      @focus="hover = i"
      @blur="hover = -1"
      @click="onSelect(i)"
      @keydown="onKeydown($event, i)"
    >
      <span class="fan-card__stripe" aria-hidden="true" />
      <slot name="face" :index="i" />
      <slot name="dossier" :index="i" />
    </div>
  </div>
</template>

<style scoped>
.fan-stage {
  position: relative;
  width: 760px;
  height: 600px;
  margin: 0 auto;
  perspective: 1600px;
  perspective-origin: 50% 60%;
}

.fan-card {
  position: absolute;
  left: 0;
  top: 0;
  overflow: hidden;
  cursor: pointer;
  /* 扑克牌质感：纸白底 + 内嵌细框 + 12px 圆角 */
  background: linear-gradient(180deg, #ffffff 0%, #fcfcff 100%);
  border: 1px solid var(--line);
  border-radius: 12px;
  box-shadow: 0 1px 2px rgba(16, 24, 40, 0.06), 0 14px 28px -20px rgba(16, 24, 40, 0.5);
  transform-origin: 50% 100%;
  -webkit-font-smoothing: antialiased;
  transition:
    width var(--card-trans-w, 440ms) var(--ease),
    height var(--card-trans-w, 440ms) var(--ease),
    transform var(--card-trans-t, 460ms) var(--spring),
    box-shadow 0.32s,
    border-color 0.26s,
    opacity 0.3s;
}
/* 内嵌牌框（避开 5px，不挡点击） */
.fan-card::before {
  content: '';
  position: absolute;
  inset: 5px;
  z-index: 4;
  border: 1px solid color-mix(in srgb, var(--c) 16%, var(--line));
  border-radius: 8px;
  pointer-events: none;
}
.fan-card:hover {
  box-shadow: 0 2px 6px rgba(16, 24, 40, 0.08), 0 30px 50px -26px rgba(16, 24, 40, 0.55);
}
.fan-card.is-hot {
  border-color: color-mix(in srgb, var(--c) 46%, transparent);
  box-shadow:
    0 2px 6px rgba(16, 24, 40, 0.08),
    0 34px 56px -26px color-mix(in srgb, var(--c) 45%, rgba(16, 24, 40, 0.5));
}
.fan-card.is-drawn {
  cursor: default;
  border-color: color-mix(in srgb, var(--c) 24%, transparent);
  box-shadow: 0 50px 90px -50px color-mix(in srgb, var(--c) 55%, transparent),
    0 2px 6px rgba(16, 24, 40, 0.06);
  transform-origin: 50% 0%;
}
.fan-card.is-drawn::before {
  border-color: color-mix(in srgb, var(--c) 22%, var(--line));
}
.fan-card.is-dim {
  opacity: 0.92;
}
.fan-card__stripe {
  position: absolute;
  left: 0;
  right: 0;
  top: 0;
  height: 3px;
  z-index: 5;
  background: linear-gradient(90deg, var(--c), rgba(255, 255, 255, 0) 90%);
  opacity: 0;
  transition: opacity 0.25s;
}
.fan-card.is-hot .fan-card__stripe,
.fan-card.is-drawn .fan-card__stripe {
  opacity: 1;
}

@media (max-width: 1180px) {
  .fan-stage {
    transform: scale(0.84);
    transform-origin: top center;
  }
}
@media (max-width: 760px) {
  .fan-stage {
    transform: scale(0.62);
  }
}
@media (prefers-reduced-motion: reduce) {
  .fan-card {
    transition: none;
  }
}
</style>
