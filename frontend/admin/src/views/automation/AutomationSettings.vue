<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import {
  archiveAutomationSchedule,
  createAutomationSchedule,
  listAutomationSchedules,
  runAutomationSchedule,
  updateAutomationSchedule,
  type AutomationSchedule,
} from '@/api/automation'

const rows = ref<AutomationSchedule[]>([])
const loading = ref(false)
const dialog = ref(false)
const creating = ref(false)
const editingId = ref<number | null>(null)
const form = ref({
  source_key: '',
  source_name: '',
  source_type: 'shixiseng',
  industry: 'internet_it',
  keywords: '前端,后端,Java,Python,测试',
  interval_days: 1,
})

async function load() {
  loading.value = true
  try {
    rows.value = (await listAutomationSchedules()).items
  } finally {
    loading.value = false
  }
}

async function create() {
  if (!form.value.source_key || !form.value.source_name) {
    ElMessage.warning('source_key 和名称不能为空')
    return
  }
  creating.value = true
  try {
    if (editingId.value) {
      await updateAutomationSchedule(editingId.value, {
        source_name: form.value.source_name,
        source_type: form.value.source_type,
        industry: form.value.industry,
        keywords: form.value.keywords,
        interval_days: form.value.interval_days,
      })
      ElMessage.success('已更新调度')
    } else {
      await createAutomationSchedule(form.value)
      ElMessage.success('已创建自动化调度')
    }
    dialog.value = false
    editingId.value = null
    await load()
  } finally {
    creating.value = false
  }
}

function openCreate() {
  editingId.value = null
  form.value = {
    source_key: '',
    source_name: '',
    source_type: 'shixiseng',
    industry: 'internet_it',
    keywords: '前端,后端,Java,Python,测试',
    interval_days: 1,
  }
  dialog.value = true
}

function openEdit(row: AutomationSchedule) {
  editingId.value = row.id
  form.value = {
    source_key: row.source_key,
    source_name: row.source_name,
    source_type: row.source_type,
    industry: row.industry || 'internet_it',
    keywords: row.keywords || '',
    interval_days: row.interval_days,
  }
  dialog.value = true
}

async function archive(row: AutomationSchedule) {
  await archiveAutomationSchedule(row.id)
  ElMessage.success('已停用调度')
  await load()
}

async function toggle(row: AutomationSchedule) {
  await updateAutomationSchedule(row.id, { is_active: !row.is_active })
  await load()
}

async function run(row: AutomationSchedule) {
  const res = await runAutomationSchedule(row.id)
  ElMessage.success(`已创建 Agent 任务 #${res.task_id}`)
  await load()
}

onMounted(load)
</script>

<template>
  <div class="automation">
    <div class="head">
      <div>
        <h2>自动化采集</h2>
        <p class="sub">按行业配置采集任务；Agent 自己执行采集 → staging → 管线 → 聚合≥10 → 画像。</p>
      </div>
      <el-button type="primary" @click="openCreate">新增调度</el-button>
    </div>

    <el-table :data="rows" v-loading="loading" stripe>
      <el-table-column prop="id" label="ID" width="60" />
      <el-table-column prop="source_name" label="名称" min-width="160" />
      <el-table-column prop="source_type" label="采集源" width="100" />
      <el-table-column prop="industry" label="行业" width="120" />
      <el-table-column prop="keywords" label="关键词" min-width="220" show-overflow-tooltip />
      <el-table-column prop="interval_days" label="间隔(天)" width="90" />
      <el-table-column label="启用" width="80">
        <template #default="{ row }">
          <el-switch :model-value="row.is_active" @change="toggle(row)" />
        </template>
      </el-table-column>
      <el-table-column label="最近执行" width="180">
        <template #default="{ row }">{{ row.last_run_at ? new Date(row.last_run_at).toLocaleString() : '—' }}</template>
      </el-table-column>
      <el-table-column label="操作" width="180">
        <template #default="{ row }">
          <el-button link type="primary" @click="run(row)">立即跑</el-button>
          <el-button link @click="openEdit(row)">编辑</el-button>
          <el-button link type="danger" @click="archive(row)">停用</el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="dialog" :title="editingId ? '编辑自动化调度' : '新增自动化调度'" width="520px">
      <el-form label-width="100px">
        <el-form-item label="唯一 key"><el-input v-model="form.source_key" :disabled="!!editingId" /></el-form-item>
        <el-form-item label="名称"><el-input v-model="form.source_name" /></el-form-item>
        <el-form-item label="采集源">
          <el-select v-model="form.source_type" style="width: 100%">
            <el-option label="实习僧" value="shixiseng" />
            <el-option label="BOSS 直聘（浏览器采集，需先导入登录态）" value="boss_browser" />
            <el-option label="智联招聘" value="zhaopin" />
          </el-select>
        </el-form-item>
        <el-form-item label="行业"><el-input v-model="form.industry" /></el-form-item>
        <el-form-item label="关键词"><el-input v-model="form.keywords" placeholder="逗号分隔" /></el-form-item>
        <el-form-item label="间隔(天)"><el-input-number v-model="form.interval_days" :min="0.1" :max="365" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialog = false">取消</el-button>
        <el-button type="primary" :loading="creating" @click="create">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  margin-bottom: 16px;
}
.head h2 {
  margin: 0 0 6px;
}
.sub {
  margin: 0;
  color: #909399;
  font-size: 13px;
}
</style>
