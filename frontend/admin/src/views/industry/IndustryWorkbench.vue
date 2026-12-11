<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  bulkApproveFamilies,
  createFamily,
  createIndustry,
  deleteFamily,
  deleteIndustry,
  generateFamilies,
  listFamilies,
  listIndustries,
  updateIndustry,
  type Industry,
  type JobFamily,
} from '@/api/industry'

const industries = ref<Industry[]>([])
const props = defineProps<{ embedded?: boolean }>()
const families = ref<JobFamily[]>([])
const currentCode = ref('')
const selected = ref<JobFamily[]>([])
const loading = ref(false)
const generating = ref(false)
const industryDialog = ref(false)
const familyDialog = ref(false)
const industryForm = ref({ code: '', name: '' })
const familyForm = ref({ title: '' })

const currentIndustry = computed(() =>
  industries.value.find((item) => item.code === currentCode.value),
)

/** 后端没起来 / 502 时不要把整页打成未捕获异常：留一句可读提示 + 重试 */
const loadError = ref('')

async function loadIndustries() {
  const data = await listIndustries(true)
  industries.value = data.items
  if (!currentCode.value && industries.value.length) {
    currentCode.value = industries.value[0].code
  }
}

async function loadFamilies() {
  if (!currentCode.value) {
    families.value = []
    return
  }
  loading.value = true
  try {
    const data = await listFamilies({ industry_code: currentCode.value })
    families.value = data.items
  } finally {
    loading.value = false
  }
}

async function refresh() {
  loadError.value = ''
  try {
    await loadIndustries()
    await loadFamilies()
  } catch (err) {
    const status = (err as { response?: { status?: number } })?.response?.status
    loadError.value = status
      ? `行业字典加载失败（接口 ${status}），任务数据没有受影响。`
      : '连不上后端，行业字典暂时读不到。'
    industries.value = []
    families.value = []
  }
}

async function selectIndustry(code: string) {
  currentCode.value = code
  await loadFamilies()
}

async function submitIndustry() {
  if (!industryForm.value.code || !industryForm.value.name) {
    ElMessage.warning('code 和名称不能为空')
    return
  }
  await createIndustry(industryForm.value)
  industryDialog.value = false
  industryForm.value = { code: '', name: '' }
  await refresh()
}

async function submitFamily() {
  if (!currentCode.value || !familyForm.value.title.trim()) return
  await createFamily({
    industry_code: currentCode.value,
    title: familyForm.value.title.trim(),
  })
  familyDialog.value = false
  familyForm.value.title = ''
  await loadFamilies()
}

async function doGenerate() {
  if (!currentCode.value) return
  generating.value = true
  try {
    const data = await generateFamilies(currentCode.value, 10)
    if (!data.total) {
      ElMessage.warning('未生成新草案（可能没有可用模型，或已全部存在）')
    } else {
      ElMessage.success(`生成 ${data.total} 个草案`)
    }
    await loadFamilies()
  } finally {
    generating.value = false
  }
}

async function approveSelected() {
  const ids = selected.value.filter((row) => row.status === 'draft').map((row) => row.id)
  if (!ids.length) {
    ElMessage.warning('请选择草案')
    return
  }
  await bulkApproveFamilies(ids)
  ElMessage.success(`已通过 ${ids.length} 个岗位族`)
  await loadFamilies()
}

async function toggleIndustry() {
  const row = currentIndustry.value
  if (!row) return
  try {
    await updateIndustry(row.code, { is_active: !row.is_active })
    await refresh()
  } catch {
    // 409 已由 request 拦截器提示
  }
}

async function removeFamily(row: JobFamily) {
  await ElMessageBox.confirm(`停用岗位族「${row.title}」？`, '提示', { type: 'warning' })
  await deleteFamily(row.id)
  await loadFamilies()
}

async function removeIndustry() {
  const row = currentIndustry.value
  if (!row) return
  await ElMessageBox.confirm(`停用行业「${row.name}」？`, '提示', { type: 'warning' })
  try {
    await deleteIndustry(row.code)
    await refresh()
  } catch {
    // 409 已提示
  }
}

onMounted(refresh)
</script>

<template>
  <div class="workbench">
    <div v-if="!props.embedded" class="page-head">
      <div>
        <h2>行业与岗位族</h2>
        <p class="sub">行业字典、岗位族草案与采集目标（F1）。</p>
      </div>
      <el-button type="primary" @click="industryDialog = true">新增行业</el-button>
    </div>

    <div v-if="loadError" class="load-error">
      <span>{{ loadError }}</span>
      <el-button text type="primary" @click="refresh">重试</el-button>
    </div>

    <div class="layout">
      <el-card class="industry-panel" shadow="never">
        <template #header>
          <div class="panel-head">
            <span class="panel-title">
              行业
              <span class="count">{{ industries.length }}</span>
            </span>
            <el-button text type="primary" @click="industryDialog = true">新增</el-button>
          </div>
        </template>
        <el-menu :default-active="currentCode" class="industry-menu">
          <el-menu-item
            v-for="item in industries"
            :key="item.code"
            :index="item.code"
            @click="selectIndustry(item.code)"
          >
            <span class="ind-name">{{ item.name }}</span>
            <el-tag v-if="!item.is_active" size="small" type="info" class="tag">停用</el-tag>
          </el-menu-item>
          <div v-if="!industries.length" class="ind-empty">还没有行业，先「新增」</div>
        </el-menu>
      </el-card>

      <el-card class="family-panel" shadow="never">
        <template #header>
          <div class="panel-head">
            <span class="panel-title">{{ currentIndustry?.name || '请选择行业' }}</span>
            <div class="actions">
              <el-button type="primary" :disabled="!currentCode" :loading="generating" @click="doGenerate">
                生成草案
              </el-button>
              <el-button :disabled="!currentCode" @click="familyDialog = true">新增岗位族</el-button>
              <el-button type="success" plain :disabled="!selected.length" @click="approveSelected">
                批量通过
              </el-button>
              <el-button text type="warning" :disabled="!currentCode" @click="toggleIndustry">
                {{ currentIndustry?.is_active ? '停用行业' : '恢复行业' }}
              </el-button>
              <el-button text type="danger" :disabled="!currentCode" @click="removeIndustry">
                删除行业
              </el-button>
            </div>
          </div>
        </template>

        <el-table :data="families" v-loading="loading" stripe @selection-change="selected = $event">
          <el-table-column type="selection" width="44" />
          <el-table-column prop="title" label="岗位族" min-width="160" />
          <el-table-column prop="status" label="状态" width="100">
            <template #default="{ row }">
              <el-tag :type="row.status === 'approved' ? 'success' : 'info'">
                {{ row.status }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="source" label="来源" width="90" />
          <el-table-column prop="sample_target" label="目标样本" width="100" />
          <el-table-column prop="priority" label="优先级" width="90" />
          <el-table-column label="操作" width="90">
            <template #default="{ row }">
              <el-button link type="danger" @click="removeFamily(row)">停用</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-card>
    </div>

    <el-dialog v-model="industryDialog" title="新增行业" width="420px">
      <el-form label-width="70px">
        <el-form-item label="code"><el-input v-model="industryForm.code" /></el-form-item>
        <el-form-item label="名称"><el-input v-model="industryForm.name" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="industryDialog = false">取消</el-button>
        <el-button type="primary" @click="submitIndustry">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="familyDialog" title="新增岗位族" width="420px">
      <el-form label-width="70px">
        <el-form-item label="岗位名"><el-input v-model="familyForm.title" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="familyDialog = false">取消</el-button>
        <el-button type="primary" @click="submitFamily">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.page-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  margin-bottom: 16px;
}
.page-head h2 {
  margin: 0 0 6px;
}
.sub {
  margin: 0;
  color: var(--ink-3);
  font-size: 13px;
}
.load-error {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 12px;
  padding: 9px 12px;
  border: 1px solid #f6d9d9;
  border-radius: 9px;
  background: #fff8f8;
  font-size: 12.5px;
  color: #9a4a4a;
}
.layout {
  display: grid;
  grid-template-columns: 216px minmax(0, 1fr);
  gap: 14px;
}
.industry-menu {
  border-right: 0;
  padding: 0;
}
.industry-menu :deep(.el-menu-item) {
  height: 36px;
  line-height: 36px;
  margin-bottom: 2px;
  padding: 0 10px !important;
  border-radius: 7px;
  font-size: 13px;
  color: #4a5871;
}
.industry-menu :deep(.el-menu-item:hover) {
  background: #f2f5fa;
}
.industry-menu :deep(.el-menu-item.is-active) {
  background: var(--acc-soft);
  color: #1d4ed8;
  font-weight: 560;
}
.ind-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ind-empty {
  padding: 10px 8px;
  font-size: 12.5px;
  color: var(--ink-3);
}
.tag {
  margin-left: 8px;
}
.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.panel-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  font-weight: 600;
  color: var(--ink);
}
.count {
  display: inline-flex;
  align-items: center;
  height: 18px;
  padding: 0 6px;
  border-radius: 6px;
  background: var(--acc-soft);
  color: var(--acc);
  font-size: 11.5px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.panel-head :deep(.el-button) {
  height: 26px;
  padding: 0 9px;
  font-size: 12.5px;
}
.panel-head :deep(.el-button.is-text) {
  padding: 0 6px;
}
</style>
