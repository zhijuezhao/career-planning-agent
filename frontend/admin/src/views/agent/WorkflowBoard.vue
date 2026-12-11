<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  cancelAgentTask,
  getTaskBoard,
  retryAgentTask,
  startAgentTask,
  type BoardNode,
  type BoardNodeStatus,
  type TaskBoard,
} from '@/api/agent'

const route = useRoute()
const router = useRouter()
const taskId = Number(route.params.id)

const board = ref<TaskBoard | null>(null)
const loading = ref(true)
const acting = ref(false)
const selectedKey = ref<string | null>(null)
let timer: number | null = null

const STATUS_TEXT: Record<BoardNodeStatus, string> = {
  pending: '等待',
  running: '进行中',
  completed: '完成',
  failed: '失败',
  blocked: '被阻断',
  skipped: '未执行',
}

const TASK_STATUS_TAG: Record<string, string> = {
  pending: 'info',
  running: 'warning',
  awaiting_review: 'warning',
  completed: 'success',
  failed: 'danger',
  cancelled: 'info',
}

const TASK_STATUS_TEXT: Record<string, string> = {
  pending: '排队中',
  running: '进行中',
  awaiting_review: '待审批',
  completed: '已完成',
  failed: '失败',
  cancelled: '已取消',
}

/**
 * 汇报文本 → 结构化：首行当结论，`- 键: 值` 行拆成键值对，
 * 其余原样保留。后端只保证"人读得懂的纯文本"，格式化放在展示层做。
 */
const summaryParts = computed(() => {
  const lines = (board.value?.task.summary_text || '')
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
  const headline = lines[0] || ''
  const rows: Array<{ label: string; value: string }> = []
  const rest: string[] = []
  for (const line of lines.slice(1)) {
    if (line.startsWith('- ')) {
      const body = line.slice(2)
      const at = body.indexOf(':')
      if (at > 0) rows.push({ label: body.slice(0, at).trim(), value: body.slice(at + 1).trim() })
      else rows.push({ label: '', value: body.trim() })
    } else {
      rest.push(line)
    }
  }
  return { headline, rows, rest }
})

const nodes = computed(() => board.value?.nodes ?? [])
const selected = computed<BoardNode | null>(
  () => nodes.value.find((node) => node.key === selectedKey.value) ?? null,
)

function fmt(value?: string | null) {
  if (!value) return '—'
  return new Date(value).toLocaleString('zh-CN', { hour12: false })
}

function duration(node: BoardNode) {
  if (!node.started_at) return ''
  const start = new Date(node.started_at).getTime()
  const end = node.finished_at ? new Date(node.finished_at).getTime() : Date.now()
  const seconds = Math.max(0, Math.round((end - start) / 1000))
  return seconds < 60 ? `${seconds}s` : `${Math.floor(seconds / 60)}m${seconds % 60}s`
}

async function load() {
  try {
    board.value = await getTaskBoard(taskId)
    if (!selectedKey.value && board.value.nodes.length) {
      const focus = board.value.failed_node || board.value.current_node || board.value.nodes[0].key
      selectedKey.value = focus
    }
    if (board.value.terminal) stopPolling()
  } catch {
    stopPolling()
  } finally {
    loading.value = false
  }
}

function startPolling() {
  stopPolling()
  timer = window.setInterval(load, 2000)
}

function stopPolling() {
  if (timer !== null) {
    window.clearInterval(timer)
    timer = null
  }
}

async function act(kind: 'start' | 'retry' | 'cancel') {
  acting.value = true
  try {
    if (kind === 'start') await startAgentTask(taskId)
    if (kind === 'retry') await retryAgentTask(taskId)
    if (kind === 'cancel') await cancelAgentTask(taskId)
    ElMessage.success(kind === 'cancel' ? '已提交取消' : '已提交执行，白板会自动刷新')
    selectedKey.value = null
    await load()
    if (!board.value?.terminal) startPolling()
  } finally {
    acting.value = false
  }
}

onMounted(async () => {
  await load()
  if (!board.value?.terminal) startPolling()
})

onBeforeUnmount(stopPolling)
</script>

<template>
  <div class="board-page" v-loading="loading">
    <div class="page-head">
      <div class="head-left">
        <el-button link type="primary" @click="router.push('/agent')">← 返回任务中心</el-button>
        <h2>{{ board?.workflow?.title || board?.task.task_type || '工作流' }}</h2>
        <p class="sub">
          {{ board?.workflow?.purpose || '该任务类型未登记工作流说明书，仅显示实际发生的步骤。' }}
        </p>
      </div>
      <div class="head-actions" v-if="board">
        <el-tag :type="TASK_STATUS_TAG[board.task.status] || 'info'">
          {{ TASK_STATUS_TEXT[board.task.status] || board.task.status }}
        </el-tag>
        <el-button
          v-if="board.task.status === 'pending'"
          type="success"
          :loading="acting"
          @click="act('start')"
        >执行</el-button>
        <el-button
          v-if="board.task.status === 'failed' || board.task.status === 'cancelled'"
          type="warning"
          :loading="acting"
          @click="act('retry')"
        >重试</el-button>
        <el-button
          v-if="board.task.status === 'pending' || board.task.status === 'running'"
          type="danger"
          plain
          :loading="acting"
          @click="act('cancel')"
        >取消</el-button>
      </div>
    </div>

    <!-- 只在"真的失败"时报警：任务被重试成功后，库里可能还留着上一轮的 error 文本，
         不能让它把一次成功的运行显示成失败。 -->
    <el-alert
      v-if="board?.task.error && board.task.status === 'failed'"
      class="task-error"
      type="error"
      :closable="false"
      show-icon
      :title="board.failed_node ? `在「${board.failed_node}」这一步失败` : '任务失败'"
      :description="board.task.error"
    />

    <el-alert
      v-else-if="board?.task.error && board.task.status === 'cancelled'"
      class="task-error"
      type="warning"
      :closable="false"
      show-icon
      title="任务已取消，没写完的数据不会入库"
      :description="board.task.error"
    />

    <div class="meta" v-if="board">
      <span>任务 <b>#{{ board.task.id }}</b></span>
      <span class="mono">{{ board.task.task_key }}</span>
      <span>进度 {{ board.task.progress }}%</span>
      <span>采集源 {{ board.task.adapter || '—' }}</span>
      <span>开始 {{ fmt(board.task.started_at) }}</span>
      <span v-if="board.task.finished_at">结束 {{ fmt(board.task.finished_at) }}</span>
    </div>

    <div class="canvas">
      <div
        v-for="(node, index) in nodes"
        :key="node.key"
        class="node-wrap"
      >
        <div
          class="node"
          :class="[`is-${node.status}`, { active: selectedKey === node.key }]"
          @click="selectedKey = node.key"
        >
          <div class="node-top">
            <span class="step-no">{{ index + 1 }}</span>
            <span class="node-title">{{ node.title }}</span>
            <el-tag size="small" :type="node.status === 'failed' ? 'danger' : node.status === 'completed' ? 'success' : node.status === 'running' ? 'warning' : 'info'">
              {{ STATUS_TEXT[node.status] }}
            </el-tag>
          </div>
          <p class="node-detail">{{ node.detail }}</p>
          <div class="node-foot">
            <span v-if="node.attempt > 1">第 {{ node.attempt }} 次尝试</span>
            <span v-if="node.started_at">{{ duration(node) }}</span>
            <span v-if="node.message" class="node-msg">{{ node.message }}</span>
          </div>
          <div v-if="node.error" class="node-error">{{ node.error }}</div>
        </div>
        <div v-if="index < nodes.length - 1" class="arrow">→</div>
      </div>
      <el-empty v-if="!loading && !nodes.length" description="还没有可展示的步骤" />
    </div>

    <el-card v-if="selected" class="inspector" shadow="never">
      <template #header>
        <div class="inspector-head">
          <span><b>{{ selected.title }}</b> <span class="mono">{{ selected.key }}</span></span>
          <span class="node-status">{{ STATUS_TEXT[selected.status] }}</span>
        </div>
      </template>
      <p class="inspector-line"><label>这一步做什么</label>{{ selected.detail || '—' }}</p>
      <p class="inspector-line"><label>失败意味着</label>{{ selected.on_failure || '—' }}</p>
      <p class="inspector-line" v-if="selected.message"><label>过程信息</label>{{ selected.message }}</p>
      <p class="inspector-line is-error" v-if="selected.error"><label>错误</label>{{ selected.error }}</p>
      <p class="inspector-line" v-if="selected.stats">
        <label>统计</label>
        <code class="stats">{{ JSON.stringify(selected.stats) }}</code>
      </p>
      <p class="inspector-line">
        <label>时间</label>{{ fmt(selected.started_at) }} → {{ fmt(selected.finished_at) }}
      </p>
    </el-card>

    <el-card v-if="board?.task.summary_text" class="inspector summary-card" shadow="never">
      <template #header>
        <div class="inspector-head">
          <span><b>这次跑出了什么</b></span>
          <span class="node-status">完成后自动生成</span>
        </div>
      </template>
      <p v-if="summaryParts.headline" class="summary-headline">{{ summaryParts.headline }}</p>
      <div v-if="summaryParts.rows.length" class="summary-grid">
        <div v-for="row in summaryParts.rows" :key="row.label + row.value" class="summary-row">
          <span v-if="row.label" class="summary-label">{{ row.label }}</span>
          <span class="summary-value">{{ row.value }}</span>
        </div>
      </div>
      <p v-for="line in summaryParts.rest" :key="line" class="summary-rest">{{ line }}</p>
    </el-card>

    <div class="legend">
      <span v-for="(text, key) in STATUS_TEXT" :key="key" class="legend-item">
        <i :class="`dot is-${key}`"></i>{{ text }}
      </span>
      <span class="hint">
        {{ board?.terminal ? '任务已结束，白板停止刷新' : '任务进行中，白板每 2 秒自动刷新' }}
      </span>
    </div>
  </div>
</template>

<style scoped>
.board-page {
  padding: 4px 2px 24px;
}
.page-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 12px;
}
.page-head h2 {
  margin: 4px 0 6px;
  font-size: 20px;
}
.sub {
  margin: 0;
  color: #909399;
  font-size: 13px;
  max-width: 720px;
}
.head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}
.task-error {
  margin-bottom: 12px;
}
.meta {
  display: flex;
  flex-wrap: wrap;
  gap: 18px;
  padding: 10px 14px;
  margin-bottom: 16px;
  border-radius: 8px;
  background: #f5f7fa;
  font-size: 13px;
  color: #606266;
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  color: #303133;
}
.canvas {
  display: flex;
  align-items: stretch;
  gap: 6px;
  overflow-x: auto;
  padding: 8px 2px 18px;
}
.node-wrap {
  display: flex;
  align-items: center;
  gap: 6px;
}
.node {
  display: flex;
  flex-direction: column;
  width: 268px;
  min-height: 132px;
  padding: 12px 14px 10px;
  border: 1px solid var(--line-2);
  border-left: 3px solid var(--line);
  border-radius: 10px;
  background: #fff;
  cursor: pointer;
  transition: box-shadow 0.15s ease, border-color 0.15s ease;
}
.node:hover {
  border-color: #d6e4fb;
  box-shadow: 0 6px 18px -14px rgba(15, 23, 42, 0.4);
}
.node.active {
  border-color: #bcd3fb;
  box-shadow: 0 0 0 2px rgba(37, 99, 235, 0.14);
}
.node.is-running {
  border-left-color: #e6a23c;
  animation: pulse 1.6s ease-in-out infinite;
}
.node.is-completed {
  border-left-color: #67c23a;
}
.node.is-failed {
  border-left-color: #f56c6c;
  background: #fffafa;
}
.node.is-blocked {
  border-left-color: #e6a23c;
  background: #fdfaf3;
}
.node.is-skipped {
  border-left-color: #c0c4cc;
  background: #fafafa;
  color: #909399;
}
@keyframes pulse {
  0%, 100% { box-shadow: 0 0 0 0 rgba(230, 162, 60, 0.25); }
  50% { box-shadow: 0 0 0 4px rgba(230, 162, 60, 0.05); }
}
.node-top {
  display: flex;
  align-items: center;
  gap: 8px;
}
.step-no {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 19px;
  height: 19px;
  border-radius: 6px;
  background: var(--acc-soft);
  color: var(--acc);
  font-size: 11.5px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.node-title {
  flex: 1;
  font-weight: 600;
  font-size: 13.5px;
  letter-spacing: -0.01em;
  color: var(--ink);
}
.node-detail {
  margin: 8px 0 6px;
  font-size: 12px;
  color: #6d7a90;
  line-height: 1.55;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.node-foot {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: auto;
  padding-top: 8px;
  font-size: 11.5px;
  color: var(--ink-3);
  font-variant-numeric: tabular-nums;
}
.node-msg {
  color: #6d7a90;
}
.node-error {
  margin-top: 6px;
  padding: 6px 8px;
  border-radius: 6px;
  background: #fef0f0;
  color: #f56c6c;
  font-size: 11px;
  line-height: 1.45;
  max-height: 62px;
  overflow: hidden;
}
.arrow {
  color: #c0c4cc;
  font-size: 18px;
}
.inspector {
  margin-top: 4px;
  border-radius: 10px;
}
.inspector-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 14px;
}
.node-status {
  color: #909399;
  font-size: 12px;
}
.inspector-line {
  display: flex;
  gap: 12px;
  margin: 6px 0;
  font-size: 13px;
  color: #303133;
  line-height: 1.55;
}
.inspector-line label {
  flex: 0 0 92px;
  color: #909399;
  font-size: 12px;
}
.inspector-line.is-error {
  color: #f56c6c;
}
.stats {
  white-space: pre-wrap;
  word-break: break-all;
  background: #f5f7fa;
  border-radius: 6px;
  padding: 4px 8px;
  font-size: 12px;
}
.summary-card {
  margin-top: 12px;
}
.summary-headline {
  margin: 0 0 10px;
  font-size: 13.5px;
  font-weight: 600;
  line-height: 1.7;
  color: var(--ink);
}
.summary-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 6px 18px;
}
.summary-row {
  display: flex;
  align-items: baseline;
  gap: 8px;
  font-size: 12.5px;
  line-height: 1.7;
}
.summary-label {
  flex: 0 0 auto;
  min-width: 58px;
  color: var(--ink-3);
}
.summary-value {
  color: var(--ink-2);
  font-variant-numeric: tabular-nums;
}
.summary-rest {
  margin: 6px 0 0;
  font-size: 12.5px;
  color: var(--ink-2);
}
.legend {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 16px;
  margin-top: 14px;
  font-size: 12px;
  color: #606266;
}
.legend-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #c0c4cc;
}
.dot.is-running { background: #e6a23c; }
.dot.is-completed { background: #67c23a; }
.dot.is-failed { background: #f56c6c; }
.dot.is-blocked { background: #d48806; }
.dot.is-skipped { background: #c0c4cc; }
.hint {
  margin-left: auto;
  color: #909399;
}
</style>
