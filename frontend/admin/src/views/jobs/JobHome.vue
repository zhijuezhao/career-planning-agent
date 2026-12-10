<script setup lang="ts">
/**
 * 岗位管理：两个视角合成一个一级入口。
 *
 *   ① 岗位库 —— 正式收录的岗位（增删改查、公司导航）
 *   ② 行业与岗位族 —— 行业字典 + 岗位族草案（采集目标的来源）
 *
 * 岗位族本来就是"岗位"的上游字典，拆成两个一级菜单等于让人在两个页面之间
 * 反复对照。URL 用 ?tab= 记住位置。
 */
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Jobs from '@/views/Jobs.vue'
import IndustryWorkbench from '@/views/industry/IndustryWorkbench.vue'

const route = useRoute()
const router = useRouter()

const TABS = ['library', 'taxonomy'] as const
type TabName = (typeof TABS)[number]

const initial = String(route.query.tab || 'library')
const activeTab = ref<TabName>((TABS as readonly string[]).includes(initial) ? (initial as TabName) : 'library')

watch(activeTab, (value) => {
  router.replace({ query: { ...route.query, tab: value } })
})

const subtitle = computed(() =>
  activeTab.value === 'library'
    ? '正式收录的岗位数据；来源与采集暂存在「自动化」里审批。'
    : '行业字典与岗位族：采集任务的标题就是从这里来的，草案审核通过后才会被采集使用。',
)
</script>

<template>
  <div>
    <div class="page-head">
      <div>
        <h2>岗位管理</h2>
        <p class="sub">{{ subtitle }}</p>
      </div>
    </div>

    <el-tabs v-model="activeTab" class="tabs">
      <el-tab-pane label="岗位库" name="library">
        <Jobs />
      </el-tab-pane>
      <el-tab-pane label="行业与岗位族" name="taxonomy">
        <IndustryWorkbench embedded />
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<style scoped>
.tabs {
  margin-top: -6px;
}
</style>
