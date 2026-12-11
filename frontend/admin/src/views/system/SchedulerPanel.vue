<script setup lang="ts">
/** 调度器状态（原系统配置页保留块）：进程内定时器心跳 + 已登记作业 */
import { onMounted, ref, watch } from 'vue'
import { getSchedulerStatus } from './api'

const props = defineProps<{ reloadToken?: number }>()

const status = ref('unknown')
const jobs = ref<Array<Record<string, unknown>>>([])
const loading = ref(false)

const fetchData = async () => {
  loading.value = true
  try {
    const res = await getSchedulerStatus()
    status.value = res.status
    jobs.value = res.jobs
  } catch {
    // error handled by interceptor
  } finally {
    loading.value = false
  }
}

onMounted(fetchData)
watch(() => props.reloadToken, fetchData)
</script>

<template>
  <el-card class="data-card" shadow="never" v-loading="loading">
    <template #header>
      <div class="card-header">
        <span class="card-title">调度器心跳</span>
        <div class="header-right">
          <el-tag :type="status === 'running' ? 'success' : 'info'" size="small" effect="light">
            {{ status === 'running' ? '运行中' : status }}
          </el-tag>
          <el-button text @click="fetchData">刷新</el-button>
        </div>
      </div>
    </template>

    <el-table v-if="jobs.length > 0" :data="jobs" stripe size="small">
      <el-table-column prop="name" label="任务名称" />
      <el-table-column prop="next_run" label="下次运行" />
    </el-table>

    <div v-else class="empty-line">
      <span class="dot" />
      进程内定时器当前没有登记的作业，业务调度计划见上方列表
    </div>
  </el-card>
</template>

<style scoped>
.data-card {
  border-radius: var(--r-lg);
  border: 1px solid var(--line-2);
  box-shadow: var(--sh);
}

.card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.card-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--ink);
}

.header-right {
  display: flex;
  align-items: center;
  gap: 6px;
}

.empty-line {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 4px 2px 6px;
  font-size: 12.5px;
  color: var(--ink-3);
}

.dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--line);
  box-shadow: 0 0 0 3px #f4f7fb;
}
</style>
