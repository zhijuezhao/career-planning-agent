<!-- 引导步骤条（纯展示；上一步/下一步由 GuideLayout 与各页按钮管理） -->
<script setup lang="ts">
import { computed } from 'vue'
import type { GuideStepMeta } from '@/constants/journey'

const props = defineProps<{ steps: GuideStepMeta[]; current: string }>()

const currentIndex = computed(() => {
  const index = props.steps.findIndex(step => step.key === props.current)
  return index < 0 ? 0 : index
})

function stateOf(index: number): 'done' | 'now' | 'todo' {
  if (index < currentIndex.value) return 'done'
  if (index === currentIndex.value) return 'now'
  return 'todo'
}
</script>

<template>
  <nav class="stepper-bar" aria-label="引导进度">
    <div class="stepper">
      <template v-for="(step, index) in steps" :key="step.key">
        <span class="st" :class="stateOf(index)" :aria-current="stateOf(index) === 'now' ? 'step' : undefined">
          <span class="st-b">{{ stateOf(index) === 'done' ? '✓' : index + 1 }}</span>
          <span class="st-l">{{ step.label }}</span>
        </span>
        <span v-if="index < steps.length - 1" class="ln" :class="{ done: stateOf(index) === 'done' }">
          <i />
        </span>
      </template>
    </div>
  </nav>
</template>

<style scoped>
.stepper-bar {
  padding: 14px 26px;
  border-bottom: 1px solid var(--line);
  background: rgba(250, 251, 253, 0.86);
  backdrop-filter: blur(12px);
}
.stepper {
  display: flex;
  align-items: center;
  gap: 6px;
  max-width: 780px;
  margin: 0 auto;
}
.st {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  flex: none;
  font-size: 11.5px;
  color: var(--ink-3);
  white-space: nowrap;
}
.st-b {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  border-radius: 50%;
  border: 1px solid var(--line);
  background: var(--surface);
  font-family: var(--font-mono);
  font-size: 11px;
  font-weight: 600;
  color: var(--ink-3);
  transition: background 0.2s, border-color 0.2s, color 0.2s, box-shadow 0.2s;
}
.st.done .st-b {
  border-color: rgba(18, 183, 106, 0.3);
  background: rgba(18, 183, 106, 0.12);
  color: var(--ok);
}
.st.done {
  color: var(--ink-2);
}
.st.now .st-b {
  border-color: var(--acc);
  background: var(--acc);
  color: #fff;
  box-shadow: 0 0 0 4px var(--acc-soft);
}
.st.now {
  color: var(--ink);
  font-weight: 600;
}
.ln {
  flex: 1;
  height: 2px;
  min-width: 16px;
  border-radius: 2px;
  background: var(--line-2);
  overflow: hidden;
}
.ln i {
  display: block;
  height: 100%;
  width: 0;
  background: var(--ok);
  transition: width 0.4s var(--ease);
}
.ln.done i {
  width: 100%;
}

@media (max-width: 760px) {
  .stepper-bar {
    padding: 10px 14px;
    overflow-x: auto;
  }
  .st-l {
    display: none;
  }
}
</style>
