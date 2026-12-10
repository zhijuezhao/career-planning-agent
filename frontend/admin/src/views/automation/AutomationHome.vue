<script setup lang="ts">
/**
 * 自动化：一个一级入口，三件事在同一页。
 *
 *   ① 运行记录 —— 每次采集/管线的任务和白板
 *   ② 调度计划 —— 按行业配置的定时采集 + 调度器心跳
 *
 * 为什么合并：这三块本来就是同一条流水线的三个视角（配置 → 运行 → 结果），
 * 拆成三个一级菜单会让人来回跳。URL 用 ?tab= 记住位置，可直链分享。
 */
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import TaskCenter from '@/views/agent/TaskCenter.vue'
import AutomationSettings from './AutomationSettings.vue'
import SchedulerPanel from '@/views/system/SchedulerPanel.vue'

const route = useRoute()
const router = useRouter()

const TABS = ['runs', 'schedule'] as const
type TabName = (typeof TABS)[number]

const initial = String(route.query.tab || 'runs')
const activeTab = ref<TabName>((TABS as readonly string[]).includes(initial) ? (initial as TabName) : 'runs')

watch(activeTab, (value) => {
  router.replace({ query: { ...route.query, tab: value } })
})

const subtitle = computed(() =>
  activeTab.value === 'runs'
    ? '每次采集与管线的执行记录；点「工作流」能看到每一步的状态与失败原因。'
    : '按行业配置的定时采集，到点自动创建任务并执行；下面是调度器心跳。',
)

const reloadToken = ref(0)
watch(activeTab, () => {
  reloadToken.value += 1
})
</script>

<template>
  <div>
    <div class="page-head">
      <div>
        <h2>自动化</h2>
        <p class="sub">{{ subtitle }}</p>
      </div>
    </div>

    <el-tabs v-model="activeTab" class="tabs">
      <el-tab-pane label="运行记录" name="runs">
        <TaskCenter embedded />
      </el-tab-pane>
      <el-tab-pane label="调度计划" name="schedule">
        <AutomationSettings embedded />
        <div class="scheduler">
          <SchedulerPanel :reload-token="reloadToken" />
        </div>
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<style scoped>
.tabs {
  margin-top: -6px;
}
.scheduler {
  margin-top: 18px;
}
</style>
