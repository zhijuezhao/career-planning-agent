<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Loading } from '@element-plus/icons-vue'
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
  getApproveJob,
  getBossLogin,
  getPendingReview,
  listStaging,
  rejectStaging,
  startBossLogin,
  type ApproveJob,
  type BossLoginState,
  type PendingReviewTask,
  type StagingRow,
} from '@/api/industry'
import StagingDetailDialog from './StagingDetailDialog.vue'

const router = useRouter()
const props = defineProps<{ embedded?: boolean }>()
const tasks = ref<AgentTask[]>([])
const total = ref(0)
const loading = ref(false)
const detailVisible = ref(false)
const detail = ref<AgentTask | null>(null)
const staging = ref<StagingRow[]>([])
const stagingCounts = ref<Record<string, number>>({})
const stagingLoading = ref(false)
const showAllStaging = ref(false)
const creating = ref(false)
const acting = ref(false)
const collectDialog = ref(false)
const discoveryDialog = ref(false)
const stagingDetailVisible = ref(false)
const stagingDetailId = ref<number | null>(null)

/**
 * 审批入库是慢操作（LLM 抽取 + 向量化 + 聚合，一批 20 多条要 40~90 秒）。
 * 光一个按钮转圈会让人以为卡死/后端挂了，所以给一条不会自动消失的提示，
 * 结束后主动关掉。这不是"假装在忙"，是真的还在跑。
 */
let slowActionNotice: { close: () => void } | null = null
function beginSlowAction(text: string) {
  slowActionNotice?.close()
  slowActionNotice = ElMessage({ message: text, type: 'info', duration: 0, showClose: false })
}
function endSlowAction() {
  slowActionNotice?.close()
  slowActionNotice = null
}

/**
 * 等后台入库作业跑完（后端 1~6 分钟，前端每 2 秒问一次）。
 * 期间把进度写在提示里，让人知道"还在跑"而不是"卡死了"。
 */
async function waitApproveJob(jobId: string, label: string): Promise<ApproveJob> {
  const deadline = Date.now() + 20 * 60 * 1000
  for (;;) {
    const job = await getApproveJob(jobId)
    if (job.state !== 'running') return job
    beginSlowAction(
      `${label}：已入库 ${job.raw_written}/${job.total} 条，已跑 ${Math.round(job.elapsed)} 秒（后台在算，别关页面）`,
    )
    if (Date.now() > deadline) return job
    await new Promise((resolve) => setTimeout(resolve, 2000))
  }
}
/**
 * 入库后"还差几条"：后端把没凑够 5 条的岗位组一起返回了，
 * 直接在提示里说"会计 3/5"，省得人去猜为什么通过了却不出画像。
 */
function shortageText(job: ApproveJob): string {
  const gaps = job.shortages ?? []
  if (!gaps.length) return ''
  const head = gaps
    .slice(0, 3)
    .map((item) => `${item.title} ${item.have}/5`)
    .join('、')
  const more = gaps.length > 3 ? ' 等' : ''
  return `；还差：${head}${more}（下次采集自动补）`
}

const collectForm = ref({
  adapter: 'shixiseng',
  title: '',
  max_items: 10,
  mode: 'review' as 'review' | 'auto',
})
const discoveryForm = ref({ hint: '', max_items: 10, adapter: 'shixiseng' })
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
  industry_discovery: 'AI 自主采集',
  import: '数据导入',
  noop: '冒烟测试',
}

const stagedCount = computed(() => stagingCounts.value.staged || 0)
const acceptedCount = computed(() => stagingCounts.value.accepted || 0)
const rejectedCount = computed(() => stagingCounts.value.rejected || 0)
const stagedRows = computed(() => staging.value.filter((row) => row.status === 'staged'))
const visibleStaging = computed(() =>
  showAllStaging.value ? staging.value : stagedRows.value,
)
// 待审为 0 时别只写"没有样本" —— 会让人以为采集失败，要说清"已通过/已拒绝多少条"。
const emptyStagingText = computed(() => {
  if (stagingLoading.value) return '加载中…'
  if (!staging.value.length) return '这个任务还没采到样本'
  if (stagedCount.value) return '没有待审样本'
  if (acceptedCount.value) {
    return `${acceptedCount.value} 条已通过并入库`
  }
  return `${rejectedCount.value} 条已拒绝，可开「看全部样本」`
})
const canReview = computed(
  () =>
    detail.value?.task_type === 'job_collect' ||
    detail.value?.task_type === 'industry_automation' ||
    detail.value?.task_type === 'industry_discovery',
)
// 采集完要通知管理员：按真实 staged 样本统计（失败的旧任务遗留样本也不会被漏掉）。
const pendingReview = ref<{ total_tasks: number; total_samples: number; tasks: PendingReviewTask[] }>({
  total_tasks: 0,
  total_samples: 0,
  tasks: [],
})
const awaitingCount = computed(() => pendingReview.value.total_tasks)
const pendingSamples = computed(() => pendingReview.value.total_samples)
const pendingCountOf = computed(() => {
  const map = new Map<number, number>()
  for (const item of pendingReview.value.tasks) map.set(item.task_id, item.count)
  return map
})

async function openFirstReview() {
  const first = pendingReview.value.tasks[0]
  const target = first
    ? tasks.value.find((task) => task.id === first.task_id)
    : undefined
  if (target) await openDetail(target)
}

// ── BOSS 登录 ────────────────────────────────────────────────────────────────
// 登录窗口只能在宿主机弹（容器里的 Chrome 在虚拟屏上），后端只是个转发器：
// 登录桥在线 → 真的弹窗；不在线 → 告诉用户怎么把桥开起来，别让他干等。
const loginVisible = ref(false)
const loginState = ref<BossLoginState | null>(null)
const loginLoading = ref(false)
const loginStarting = ref(false)
const loginError = ref('')
let loginTimer: number | null = null

const loginWindowText: Record<string, string> = {
  waiting: '等你处理',
  logged_in: '登录成功',
  verified: '验证已通过',
  error: '出错了',
  expired: '窗口超时',
  closed: '窗口已关闭',
  none: '还没弹过',
}

async function refreshLogin() {
  loginLoading.value = true
  try {
    loginState.value = await getBossLogin()
  } catch {
    loginState.value = null
  } finally {
    loginLoading.value = false
  }
}

async function openLogin() {
  loginVisible.value = true
  loginError.value = ''
  await refreshLogin()
  stopLoginPolling()
  // 只有"正在等你登录"才轮询，别在后台一直打接口。
  loginTimer = window.setInterval(() => {
    if (loginState.value?.window === 'waiting') void refreshLogin()
    else stopLoginPolling()
  }, 3000)
}

function stopLoginPolling() {
  if (loginTimer !== null) {
    window.clearInterval(loginTimer)
    loginTimer = null
  }
}

async function doStartLogin() {
  loginStarting.value = true
  loginError.value = ''
  try {
    await startBossLogin()
    ElMessage.success('登录窗口已弹出，去那个 Chrome 里登录')
    await refreshLogin()
  } catch (err) {
    const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail
    loginError.value = detail || '没能弹出登录窗口'
  } finally {
    loginStarting.value = false
  }
}

function closeLogin() {
  loginVisible.value = false
  stopLoginPolling()
}

const loadError = ref('')

async function loadTasks() {
  loading.value = true
  loadError.value = ''
  try {
    const data = await listAgentTasks({ limit: 100 })
    tasks.value = data.items
    total.value = data.total
    try {
      pendingReview.value = await getPendingReview()
    } catch {
      pendingReview.value = { total_tasks: 0, total_samples: 0, tasks: [] }
    }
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
    const auto = collectForm.value.mode === 'auto'
    const task = await createAgentTask({
      task_type: 'job_collect',
      adapter: collectForm.value.adapter,
      // 全行业采集：不再硬编码 internet_it，行业由岗位自身/模型抽取决定
      input: {
        titles: [collectForm.value.title.trim()],
        max_items: collectForm.value.max_items,
        max_pages: 1,
        // 自动入库：采集完直接进管线，不等人工审核
        auto_approve: auto,
      },
    })
    await startAgentTask(task.id)
    collectDialog.value = false
    ElMessage.success(auto ? '采集并入库任务已提交' : '采集任务已提交，抓完进待审')
    await loadTasks()
  } finally {
    creating.value = false
  }
}

async function createDiscovery() {
  creating.value = true
  try {
    const task = await createAgentTask({
      task_type: 'industry_discovery',
      adapter: discoveryForm.value.adapter,
      input: {
        hint: discoveryForm.value.hint.trim(),
        max_items: discoveryForm.value.max_items,
        max_pages: 1,
      },
    })
    await startAgentTask(task.id)
    discoveryDialog.value = false
    ElMessage.success('AI 自主采集已提交：会先定行业与岗位族，再采集入库')
    await loadTasks()
  } finally {
    creating.value = false
  }
}

async function loadStaging(taskId: number) {
  stagingLoading.value = true
  try {
    const data = await listStaging(taskId)
    staging.value = data.items
    stagingCounts.value = data.counts || {}
  } finally {
    stagingLoading.value = false
  }
}

async function openDetail(row: AgentTask) {
  detail.value = await getAgentTask(row.id)
  detailVisible.value = true
  staging.value = []
  stagingCounts.value = {}
  showAllStaging.value = false
  if (row.task_type !== 'noop') {
    await loadStaging(row.id)
  }
}

/** 审批/拒绝后：刷新暂存 + 任务状态（没有待审样本时后端会自动收口成已完成）。 */
async function refreshAfterReview() {
  if (!detail.value) return
  await loadStaging(detail.value.id)
  detail.value = await getAgentTask(detail.value.id)
  await loadTasks()
}

/**
 * 提交入库并等它跑完。
 *
 * 后端同一时间只跑一个入库作业：如果点的时候上一批还在跑，会返回同一个 `job_id`
 * （`started=false`）。那种情况下先等它跑完，再重新提交本次这批——否则用户这一下
 * 就白点了（数据没进库、界面还提示成功）。
 */
async function runApprove(ids: number[], label: string): Promise<ApproveJob> {
  let start = await approveStaging(ids)
  let rounds = 0
  while (!start.started && rounds < 3) {
    const busy = await waitApproveJob(start.job_id, '等上一批入库跑完')
    if (busy.state === 'failed') return busy
    start = await approveStaging(ids)
    rounds += 1
  }
  return waitApproveJob(start.job_id, label)
}

async function approveAllStaging() {
  const ids = stagedRows.value.map((row) => row.id)
  if (!ids.length) {
    ElMessage.warning('没有待审批样本')
    return
  }
  acting.value = true
  beginSlowAction(`正在提交 ${ids.length} 条入库…`)
  try {
    const job = await runApprove(ids, '正在入库')
    if (job.state === 'failed') {
      ElMessage.error(job.message || '入库失败')
    } else {
      const tail = job.flagged ? `，其中 ${job.flagged} 条标记为 C 级` : ''
      ElMessage.success(`${job.message}${tail}${shortageText(job)}`)
    }
    await refreshAfterReview()
  } finally {
    endSlowAction()
    acting.value = false
  }
}

async function rejectAllStaging() {
  const ids = stagedRows.value.map((row) => row.id)
  if (!ids.length) return
  acting.value = true
  beginSlowAction(`正在拒绝 ${ids.length} 条…`)
  try {
    const result = await rejectStaging(ids, 'manual')
    ElMessage.success(`已拒绝 ${result.rejected} 条`)
    await refreshAfterReview()
  } finally {
    endSlowAction()
    acting.value = false
  }
}

async function approveOne(id: number) {
  acting.value = true
  beginSlowAction('正在提交入库…')
  try {
    const job = await runApprove([id], '正在入库')
    if (job.state === 'failed') {
      ElMessage.error(job.message || '入库失败')
    } else {
      ElMessage.success(
        job.accepted ? `已通过并入正式库${shortageText(job)}` : '这条不在待审状态，已跳过',
      )
    }
    stagingDetailVisible.value = false
    await refreshAfterReview()
  } finally {
    endSlowAction()
    acting.value = false
  }
}

async function rejectOne(id: number) {
  acting.value = true
  beginSlowAction('正在拒绝…')
  try {
    await rejectStaging([id], 'manual')
    ElMessage.success('已拒绝')
    stagingDetailVisible.value = false
    await refreshAfterReview()
  } finally {
    endSlowAction()
    acting.value = false
  }
}

function openStaging(row: StagingRow) {
  stagingDetailId.value = row.id
  stagingDetailVisible.value = true
}

function onStagingDecision(action: 'approve' | 'reject', id: number) {
  if (action === 'approve') approveOne(id)
  else rejectOne(id)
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

function stagingStatusText(status: string) {
  return { staged: '待审核', accepted: '已通过', rejected: '已拒绝' }[status] || status
}

onMounted(async () => {
  await loadTasks()
  try {
    sources.value = (await listAutomationSources()).sources
  } catch {
    // 下拉退回内置两项，不阻塞列表
  }
})

onUnmounted(stopLoginPolling)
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
        <el-button plain @click="discoveryDialog = true">AI 自主采集</el-button>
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
        <el-button @click="openLogin">登录 BOSS</el-button>
        <el-button plain @click="createNoop" :loading="creating">冒烟测试</el-button>
        <el-button plain @click="discoveryDialog = true">AI 自主采集</el-button>
        <el-button type="primary" @click="collectDialog = true">新建采集任务</el-button>
      </div>
    </div>

    <div v-if="loadError" class="load-error">
      <span>{{ loadError }}</span>
      <el-button text type="primary" @click="loadTasks">重试</el-button>
    </div>

    <div v-if="awaitingCount" class="review-banner">
      <span class="banner-dot" />
      <span>
        有 <b>{{ awaitingCount }}</b> 个任务、<b>{{ pendingSamples }}</b> 条采集样本在等审核，点「详情」逐条看就能通过入库
      </span>
      <el-button text type="primary" size="small" @click="openFirstReview">去看待审</el-button>
    </div>

    <el-table :data="tasks" v-loading="loading" stripe>
      <el-table-column prop="id" label="ID" width="64" />
      <el-table-column prop="task_key" label="任务标识" min-width="168" show-overflow-tooltip>
        <template #default="{ row }"><span class="mono">{{ row.task_key }}</span></template>
      </el-table-column>
      <el-table-column label="类型" width="112">
        <template #default="{ row }">{{ typeText[row.task_type] || row.task_type }}</template>
      </el-table-column>
      <el-table-column label="状态" width="152">
        <template #default="{ row }">
          <el-tag :type="statusTag[row.status] || 'info'">
            {{ statusText[row.status] || row.status }}
          </el-tag>
          <el-tag
            v-if="pendingCountOf.get(row.id)"
            size="small"
            type="warning"
            effect="plain"
            class="pending-tag"
          >
            待审 {{ pendingCountOf.get(row.id) }}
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

    <el-dialog v-model="collectDialog" title="新建采集任务" width="440px">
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
          <el-input v-model="collectForm.title" placeholder="例如：会计 / 物流专员 / 前端开发（不限行业）" />
        </el-form-item>
        <el-form-item label="最多条数">
          <el-input-number v-model="collectForm.max_items" :min="1" :max="50" />
        </el-form-item>
        <el-form-item label="采集后">
          <el-radio-group v-model="collectForm.mode">
            <el-radio-button value="review">先进暂存，人工审核</el-radio-button>
            <el-radio-button value="auto">采集并入库</el-radio-button>
          </el-radio-group>
          <div class="form-hint">
            {{
              collectForm.mode === 'auto'
                ? '抓完直接清洗入库，跳过审核；结果仍会留在采集暂存里可回看。'
                : '抓完停在「待审批」，你在详情里逐条看合规性再通过。'
            }}
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="collectDialog = false">取消</el-button>
        <el-button type="primary" :loading="creating" @click="createCollect">创建并执行</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="discoveryDialog" title="AI 自主采集" width="460px">
      <el-form label-width="90px">
        <el-form-item label="方向描述">
          <el-input
            v-model="discoveryForm.hint"
            type="textarea"
            :rows="2"
            placeholder="例如：新能源 / 医疗器械 / 连锁零售 / 人工智能应用开发（留空=全行业）"
          />
          <div class="form-hint">不用填行业编码：模型先定行业与岗位族（不限行业），再自动采集入库。</div>
        </el-form-item>
        <el-form-item label="采集源">
          <el-select v-model="discoveryForm.adapter" style="width: 100%">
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
        <el-form-item label="每个岗位族">
          <el-input-number v-model="discoveryForm.max_items" :min="1" :max="50" />
          <span class="unit">条</span>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="discoveryDialog = false">取消</el-button>
        <el-button type="primary" :loading="creating" @click="createDiscovery">开始自主采集</el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="loginVisible"
      title="登录 BOSS"
      width="480px"
      @close="closeLogin"
    >
      <div class="login-body">
        <p class="login-lead">
          点下面的按钮，会在<b>你的电脑上</b>弹出一个 Chrome 窗口，打开 BOSS 登录页；
          你扫码或输密码登录后，这里会自动变成「已登录」，采集时自动带上登录态。
        </p>
        <el-descriptions :column="2" size="small" border>
          <el-descriptions-item label="登录态">
            <el-tag v-if="loginState?.logged_in" type="success" size="small">已登录</el-tag>
            <el-tag v-else type="info" size="small">未登录</el-tag>
            <span v-if="loginState?.cookie_count" class="login-muted">
              {{ loginState.cookie_count }} 条 Cookie
            </span>
          </el-descriptions-item>
          <el-descriptions-item label="登录窗口">
            {{ loginWindowText[loginState?.window || 'none'] || loginState?.window }}
          </el-descriptions-item>
          <el-descriptions-item label="导出时间">
            {{ loginState?.updated_at || '—' }}
          </el-descriptions-item>
          <el-descriptions-item label="弹窗通道">
            <el-tag :type="loginState?.bridge ? 'success' : 'warning'" size="small">
              {{ loginState?.bridge ? '宿主机登录桥在线' : '登录桥未运行' }}
            </el-tag>
          </el-descriptions-item>
        </el-descriptions>

        <el-alert
          v-if="loginError"
          type="error"
          :closable="false"
          show-icon
          :title="loginError"
          class="login-alert"
        >
          <div class="login-fix">
            在仓库根目录运行一次，然后重新点按钮：
            <code>python backend/scripts/login_bridge.py</code>
          </div>
        </el-alert>
        <div v-else-if="loginState?.window === 'waiting'" class="login-waiting">
          <el-icon class="is-loading"><Loading /></el-icon>
          窗口已弹出，等你登录…登录完成后这里会自动更新
        </div>
        <div v-else-if="loginState?.hint" class="login-hint">{{ loginState.hint }}</div>
      </div>
      <template #footer>
        <el-button @click="closeLogin">关闭</el-button>
        <el-button :loading="loginLoading" @click="refreshLogin">刷新状态</el-button>
        <el-button type="primary" :loading="loginStarting" @click="doStartLogin">
          弹出登录窗口
        </el-button>
      </template>
    </el-dialog>

    <el-drawer v-model="detailVisible" title="任务详情" size="640px">
      <template v-if="detail">
        <el-alert
          v-if="detail.status === 'awaiting_review' && stagedCount"
          type="warning"
          :closable="false"
          show-icon
          class="review-alert"
          :title="`有 ${stagedCount} 条采集样本等你审核`"
          description="展开下方「采集暂存」逐条看合规性，通过后自动进正式库；全部处理完任务会自己收尾成已完成。"
        />
        <el-descriptions :column="2" border size="small" class="meta">
          <el-descriptions-item label="task_key" :span="2">
            <span class="mono">{{ detail.task_key }}</span>
          </el-descriptions-item>
          <el-descriptions-item label="类型">
            {{ typeText[detail.task_type] || detail.task_type }}
          </el-descriptions-item>
          <el-descriptions-item label="状态">
            <el-tag :type="statusTag[detail.status] || 'info'" size="small">
              {{ statusText[detail.status] || detail.status }}
            </el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="进度">{{ detail.progress }}%</el-descriptions-item>
          <el-descriptions-item label="错误">{{ detail.error || '—' }}</el-descriptions-item>
        </el-descriptions>

        <div class="drawer-actions">
          <el-button size="small" type="primary" plain @click="router.push(`/agent/tasks/${detail.id}/board`)">
            打开工作流白板
          </el-button>
        </div>

        <template v-if="canReview">
          <div class="review-head">
            <h4>采集暂存</h4>
            <el-switch
              v-model="showAllStaging"
              size="small"
              active-text="看全部样本"
              inline-prompt
            />
          </div>
          <div class="review-chips">
            <span class="chip chip-warn">待审 {{ stagedCount }}</span>
            <span class="chip chip-ok">已通过 {{ acceptedCount }}</span>
            <span class="chip chip-bad">已拒绝 {{ rejectedCount }}</span>
            <span v-if="!stagedCount" class="chip-note">没有待审样本了</span>
          </div>
          <div class="staging-actions">
            <el-button
              size="small"
              type="success"
              :disabled="!stagedCount"
              :loading="acting"
              @click="approveAllStaging"
            >
              全部通过（{{ stagedCount }}）
            </el-button>
            <el-button
              size="small"
              type="danger"
              plain
              :disabled="!stagedCount"
              :loading="acting"
              @click="rejectAllStaging"
            >
              全部拒绝
            </el-button>
            <span class="staging-tip">
              {{
                acting
                  ? '正在跑清洗/抽取，通常 10–30 秒，别关页面…'
                  : '通过 = 人的判断优先，闸门不会再改判'
              }}
            </span>
          </div>
          <el-table
            :data="visibleStaging"
            v-loading="stagingLoading"
            size="small"
            max-height="280"
            :empty-text="emptyStagingText"
          >
            <el-table-column prop="title" label="岗位" min-width="132" show-overflow-tooltip />
            <el-table-column prop="company" label="公司" min-width="104" show-overflow-tooltip />
            <el-table-column prop="city" label="城市" width="66" />
            <el-table-column label="状态" width="78">
              <template #default="{ row }">
                <el-tag
                  size="small"
                  :type="row.status === 'accepted' ? 'success' : row.status === 'rejected' ? 'danger' : 'warning'"
                  effect="light"
                >
                  {{ stagingStatusText(row.status) }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="原因" width="98" show-overflow-tooltip>
              <template #default="{ row }">
                <span class="muted">{{ row.reject_reason || row.reject_code || '—' }}</span>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="104" fixed="right">
              <template #default="{ row }">
                <el-button link type="primary" @click="openStaging(row)">查看</el-button>
                <el-button
                  v-if="row.status === 'staged'"
                  link
                  type="success"
                  @click="approveOne(row.id)"
                >
                  通过
                </el-button>
                <el-button
                  v-else-if="row.status === 'rejected'"
                  link
                  type="warning"
                  @click="approveOne(row.id)"
                >
                  改判
                </el-button>
              </template>
            </el-table-column>
          </el-table>
        </template>

        <h4>汇报</h4>
        <pre class="summary">{{ detail.summary_text || '暂无汇报' }}</pre>

        <h4>步骤时间线</h4>
        <p v-if="!detail.steps?.length" class="step-empty">还没有步骤</p>
        <el-timeline v-else class="timeline">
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
      </template>
    </el-drawer>

    <StagingDetailDialog
      v-model="stagingDetailVisible"
      :staging-id="stagingDetailId"
      @decision="onStagingDecision"
    />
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
.review-banner {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
  padding: 8px 12px;
  border: 1px solid #f3e2c4;
  border-radius: 9px;
  background: #fffdf7;
  font-size: 12.5px;
  color: #7c5a1c;
}
.review-banner b {
  color: #a86612;
}
.banner-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #e8a33d;
}
.pending-tag {
  margin-left: 4px;
}
.login-body {
  font-size: 13px;
  color: var(--ink);
}
.login-lead {
  margin: 0 0 12px;
  line-height: 1.7;
  color: #4b5563;
}
.login-muted {
  margin-left: 6px;
  color: #8a94a6;
  font-size: 12px;
}
.login-alert {
  margin-top: 12px;
}
.login-fix {
  margin-top: 4px;
  font-size: 12px;
  line-height: 1.6;
}
.login-fix code,
.login-waiting code {
  padding: 1px 5px;
  border-radius: 4px;
  background: #f2f4f8;
  font-size: 12px;
}
.login-waiting {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 12px;
  padding: 8px 10px;
  border-radius: 8px;
  background: #f4f9ff;
  color: #2b6cb0;
  font-size: 12.5px;
}
.login-hint {
  margin-top: 12px;
  padding: 8px 10px;
  border-radius: 8px;
  background: #f7f8fa;
  color: #5b6472;
  font-size: 12.5px;
  line-height: 1.6;
}
h4 {
  margin: 20px 0 10px;
  font-size: 13px;
  font-weight: 600;
  color: var(--ink);
}
.review-alert {
  margin-bottom: 12px;
}
.meta {
  margin-bottom: 4px;
}
.step-empty {
  margin: 0;
  padding: 10px 0;
  font-size: 12.5px;
  color: var(--ink-3);
}
.timeline {
  padding-left: 2px;
}
.review-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}
.review-head h4 {
  margin: 20px 0 0;
}
.review-chips {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 10px 0 10px;
}
.chip {
  padding: 3px 9px;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 600;
}
.chip-warn {
  background: #fff6e6;
  color: #a86612;
}
.chip-ok {
  background: #eaf7ee;
  color: #2f7d4a;
}
.chip-bad {
  background: #fdeeee;
  color: #a44242;
}
.chip-note {
  font-size: 11.5px;
  color: var(--ink-3);
}
.staging-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
  flex-wrap: wrap;
}
.staging-tip {
  font-size: 11.5px;
  color: var(--ink-3);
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
.muted {
  color: var(--ink-3);
  font-size: 12px;
}
.form-hint {
  margin-top: 4px;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--ink-3);
}
.unit {
  margin-left: 8px;
  font-size: 12px;
  color: var(--ink-3);
}
</style>