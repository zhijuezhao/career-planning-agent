<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  cancelAgentTask,
  createAgentTask,
  getAgentTask,
  listAgentTasks,
  retryAgentTask,
  startAgentTask,
  type AgentTask,
} from '@/api/agent'
import { listAutomationSources, type AutomationSource } from '@/api/automation'
import {
  approveStaging,
  listStaging,
  rejectStaging,
  type StagingRow,
} from '@/api/industry'

const router = useRouter()
const props = defineProps<{ embedded?: boolean }>()
const tasks = ref<AgentTask[]>([])
const total = ref(0)
const loading = ref(false)
const detailVisible = ref(false)
const detail = ref<AgentTask | null>(null)
const staging = ref<StagingRow[]>([])
const stagingLoading = ref(false)
const creating = ref(false)
const collectDialog = ref(false)
const collectForm = ref({ adapter: 'shixiseng', title: '前端', max_items: 10 })
const sources = ref<AutomationSource[]>([])

const statusTag: Record<string, string> = {
  pending: 'info',
  running: 'warning',
  awaiting_review: 'warning',
  completed: 'success',
  failed: 'danger',
  cancelled: 'info',
}

// 界面上给人看的词，不直接暴露枚举值
const statusText: Record<string, string> = {
  pending: '待执行',
  running: '运行中',
  awaiting_review: '待审批',
  completed: '已完成',
  failed: '失败',
  cancelled: '已取消',
  archived: '已归档',
}
const typeText: Record<string, string> = {
  job_collect: '岗位采集',
  industry_automation: '行业自动化',
  import: '数据导入',
  noop: '冒烟测试',
}

const loadError = ref('')

async function loadTasks() {
  loading.value = true
  loadError.value = ''
  try {
    const data = await listAgentTasks({ limit: 100 })
    tasks.value = data.items
    total.value = data.total
  } catch (err) {
    const status = (err as { response?: { status?: number } })?.response?.status
    loadError.value = status ? `任务列表加载失败（接口 ${status}）` : '连不上后端，任务列表暂时读不到'
    tasks.value = []
    total.value = 0
  } finally {
    loading.value = false
  }
}

async function createNoop() {
  creating.value = true
  try {
    await createAgentTask({ task_type: 'noop', input: { note: 'F0 smoke' } })
    ElMessage.success('已创建 noop 任务')
    await loadTasks()
  } finally {
    creating.value = false
  }
}

async function createCollect() {
  if (!collectForm.value.title.trim()) return
  creating.value = true
  try {
    const task = await createAgentTask({
      task_type: 'job_collect',
      adapter: collectForm.value.adapter,
      industry_code: 'internet_it',
      input: {
        titles: [collectForm.value.title.trim()],
        max_items: collectForm.value.max_items,
        max_pages: 1,
      },
    })
    await startAgentTask(task.id)
    collectDialog.value = false
    ElMessage.success('采集任务已提交')
    await loadTasks()
  } finally {
    creating.value = false
  }
}

async function openDetail(row: AgentTask) {
  detail.value = await getAgentTask(row.id)
  detailVisible.value = true
  staging.value = []
  if (row.task_type === 'job_collect' || row.task_type === 'industry_automation') {
    stagingLoading.value = true
    try {
      const data = await listStaging(row.id)
      staging.value = data.items
    } finally {
      stagingLoading.value = false
    }
  }
}

async function approveAllStaging() {
  const ids = staging.value.filter((row) => row.status === 'staged').map((row) => row.id)
  if (!ids.length) {
    ElMessage.warning('没有待审批样本')
    return
  }
  const result = await approveStaging(ids)
  ElMessage.success(`通过 ${result.accepted}，拒绝 ${result.rejected}，跳过 ${result.skipped}`)
  if (detail.value) {
    staging.value = (await listStaging(detail.value.id)).items
  }
  await loadTasks()
}

async function rejectAllStaging() {
  const ids = staging.value.filter((row) => row.status === 'staged').map((row) => row.id)
  if (!ids.length) return
  const result = await rejectStaging(ids, 'manual')
  ElMessage.success(`已拒绝 ${result.rejected}`)
  if (detail.value) {
    staging.value = (await listStaging(detail.value.id)).items
  }
  await loadTasks()
}

async function doStart(row: AgentTask) {
  await startAgentTask(row.id)
  ElMessage.success('已提交执行')
  await loadTasks()
}

async function doRetry(row: AgentTask) {
  await retryAgentTask(row.id)
  ElMessage.success('已重新提交')
  await loadTasks()
}

async function doCancel(row: AgentTask) {
  await cancelAgentTask(row.id)
  ElMessage.success('已取消')
  await loadTasks()
}

function fmt(value?: string | null) {
  return value ? new Date(value).toLocaleString() : '—'
}

onMounted(async () => {
  await loadTasks()
  try {
    sources.value = (await listAutomationSources()).sources
  } catch {
    // 下拉退回内置两项，不阻塞列表
  }
})
</script>

<template>
  <div class="task-center">
    <div v-if="!props.embedded" class="page-head">
      <div>
        <h2>运行记录</h2>
        <p class="sub">行业 Agent 的任务状态、步骤与汇报；点「工作流」看每一步卡在哪。</p>
      </div>
      <div class="head-actions">
        <el-button plain @click="createNoop" :loading="creating">冒烟测试</el-button>
        <el-button type="primary" @click="collectDialog = true">新建采集任务</el-button>
      </div>
    </div>

    <!-- 嵌在「自动化」页里时，操作条贴在表格上方右侧，不再孤零零挂在标题下面 -->
    <div v-else class="toolbar">
      <div class="toolbar-note">
        <span>共 {{ total }} 条</span>
        <span class="toolbar-sep">·</span>
        <span>点「工作流」看每一步</span>
      </div>
      <div class="head-actions">
        <el-button plain @click="createNoop" :loading="creating">冒烟测试</el-button>
        <el-button type="primary" @click="collectDialog = true">新建采集任务</el-button>
      </div>
    </div>

    <div v-if="loadError" class="load-error">
      <span>{{ loadError }}</span>
      <el-button text type="primary" @click="loadTasks">重试</el-button>
    </div>

    <el-table :data="tasks" v-loading="loading" stripe>
      <el-table-column prop="id" label="ID" width="64" />
      <el-table-column prop="task_key" label="任务标识" min-width="168" show-overflow-tooltip>
        <template #default="{ row }"><span class="mono">{{ row.task_key }}</span></template>
      </el-table-column>
      <el-table-column label="类型" width="104">
        <template #default="{ row }">{{ typeText[row.task_type] || row.task_type }}</template>
      </el-table-column>
      <el-table-column label="状态" width="96">
        <template #default="{ row }">
          <el-tag :type="statusTag[row.status] || 'info'">
            {{ statusText[row.status] || row.status }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="进度" width="72">
        <template #default="{ row }">{{ row.progress }}%</template>
      </el-table-column>
      <el-table-column label="创建时间" width="170">
        <template #default="{ row }">{{ fmt(row.created_at) }}</template>
      </el-table-column>
      <el-table-column label="汇报 / 失败原因" min-width="260" show-overflow-tooltip>
        <template #default="{ row }">
          <span :class="{ 'row-error': !row.summary_json?.headline && row.error }">
            {{ row.summary_json?.headline || row.error || '—' }}
          </span>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="240" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="openDetail(row)">详情</el-button>
          <el-button link type="primary" @click="router.push(`/agent/tasks/${row.id}/board`)">
            工作流
          </el-button>
          <el-button
            v-if="row.status === 'pending'"
            link
            type="success"
            @click="doStart(row)"
          >
            执行
          </el-button>
          <el-button
            v-if="row.status === 'failed' || row.status === 'cancelled'"
            link
            type="warning"
            @click="doRetry(row)"
          >
            重试
          </el-button>
          <el-button
            v-if="row.status === 'pending' || row.status === 'running'"
            link
            type="danger"
            @click="doCancel(row)"
          >
            取消
          </el-button>
        </template>
      </el-table-column>
    </el-table>

    <div v-if="!props.embedded" class="total">共 {{ total }} 条</div>
    <el-dialog v-model="collectDialog" title="新建采集任务" width="420px">
      <el-form label-width="90px">
        <el-form-item label="采集源">
          <el-select v-model="collectForm.adapter" style="width: 100%">
            <el-option
              v-for="item in sources"
              :key="item.name"
              :label="item.requires_login ? `${item.label}（需先导入登录态）` : item.label"
              :value="item.name"
            />
            <el-option v-if="!sources.length" label="实习僧" value="shixiseng" />
            <el-option v-if="!sources.length" label="BOSS 直聘（浏览器采集）" value="boss_browser" />
          </el-select>
        </el-form-item>
        <el-form-item label="关键词">
          <el-input v-model="collectForm.title" placeholder="例如：前端" />
        </el-form-item>
        <el-form-item label="最多条数">
          <el-input-number v-model="collectForm.max_items" :min="1" :max="50" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="collectDialog = false">取消</el-button>
        <el-button type="primary" :loading="creating" @click="createCollect">创建并执行</el-button>
      </template>
    </el-dialog>

    <el-drawer v-model="detailVisible" title="任务详情" size="520px">
      <template v-if="detail">
        <el-descriptions :column="1" border>
          <el-descriptions-item label="task_key">{{ detail.task_key }}</el-descriptions-item>
          <el-descriptions-item label="类型">{{ detail.task_type }}</el-descriptions-item>
          <el-descriptions-item label="状态">{{ detail.status }}</el-descriptions-item>
          <el-descriptions-item label="进度">{{ detail.progress }}%</el-descriptions-item>
          <el-descriptions-item label="错误">{{ detail.error || '—' }}</el-descriptions-item>
        </el-descriptions>

        <div class="drawer-actions">
          <el-button size="small" type="primary" plain @click="router.push(`/agent/tasks/${detail.id}/board`)">
            打开工作流白板
          </el-button>
        </div>

        <h4>步骤时间线</h4>
        <el-empty v-if="!detail.steps?.length" description="还没有步骤" />
        <el-timeline v-else>
          <el-timeline-item
            v-for="step in detail.steps"
            :key="step.id"
            :timestamp="fmt(step.started_at)"
            :type="step.status === 'completed' ? 'success' : step.status === 'failed' ? 'danger' : 'primary'"
          >
            <b>{{ step.step_name }}</b>
            <span class="step-key">{{ step.step_key }} · {{ step.status }}</span>
            <div v-if="step.stats" class="step-stats">{{ step.stats }}</div>
            <div v-if="step.error" class="step-error">{{ step.error }}</div>
          </el-timeline-item>
        </el-timeline>

        <h4>汇报</h4>
        <pre class="summary">{{ detail.summary_text || '暂无汇报' }}</pre>

        <template v-if="detail.task_type === 'job_collect' || detail.task_type === 'industry_automation'">
          <h4>采集暂存（{{ staging.length }}）</h4>
          <div class="staging-actions">
            <el-button size="small" type="success" @click="approveAllStaging">全部通过</el-button>
            <el-button size="small" type="danger" plain @click="rejectAllStaging">全部拒绝</el-button>
          </div>
          <el-table :data="staging" v-loading="stagingLoading" size="small" max-height="260">
            <el-table-column prop="title" label="岗位" min-width="120" />
            <el-table-column prop="company" label="公司" min-width="100" />
            <el-table-column prop="status" label="状态" width="90" />
            <el-table-column prop="reject_code" label="拒绝码" width="110" />
          </el-table>
        </template>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped>
.page-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  margin-bottom: 14px;
}
.page-head h2 {
  margin: 0 0 5px;
}
.head-actions {
  display: flex;
  gap: 8px;
}
.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin: -2px 0 10px;
}
.toolbar-note {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--ink-3);
}
.toolbar-sep {
  color: #d3dbe7;
}
.sub {
  margin: 0;
  color: var(--ink-3);
  font-size: 12.5px;
}
.total {
  margin-top: 12px;
  color: var(--ink-3);
  font-size: 12.5px;
}
.load-error {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 10px;
  padding: 9px 12px;
  border: 1px solid #f6d9d9;
  border-radius: 9px;
  background: #fff8f8;
  font-size: 12.5px;
  color: #9a4a4a;
}
h4 {
  margin: 20px 0 10px;
  font-size: 13px;
  font-weight: 600;
  color: var(--ink);
}
.step-key {
  margin-left: 8px;
  color: var(--ink-3);
  font-size: 12px;
}
.step-stats {
  margin-top: 4px;
  color: var(--ink-2);
  font-size: 12px;
  word-break: break-all;
}
.step-error {
  margin-top: 4px;
  color: var(--danger);
  font-size: 12px;
}
.summary {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
  background: #f8fafc;
  border: 1px solid var(--line-2);
  padding: 12px 14px;
  border-radius: 8px;
  color: var(--ink-2);
  font-size: 12.5px;
  line-height: 1.7;
  font-family: var(--font);
}
.staging-actions {
  display: flex;
  gap: 8px;
  margin-bottom: 8px;
}
.drawer-actions {
  display: flex;
  gap: 8px;
  margin-top: 14px;
}
.row-error {
  color: var(--danger);
}
.mono {
  font-family: var(--mono);
  font-size: 12px;
  color: var(--ink-2);
}
</style>
