<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Document, Folder, FolderOpened } from '@element-plus/icons-vue'
import {
  autoClassifyFamilies,
  bulkApproveFamilies,
  classifyAllFamilies,
  createFamily,
  createIndustry,
  deleteFamily,
  deleteIndustry,
  generateFamilies,
  getFamilyTree,
  listFamilies,
  listIndustries,
  rollupFamilies,
  updateFamily,
  updateIndustry,
  type FamilyTreeNode,
  type Industry,
  type JobFamily,
} from '@/api/industry'

interface TreeViewNode extends FamilyTreeNode {
  node_key: string
  children: TreeViewNode[]
}

const industries = ref<Industry[]>([])
const props = defineProps<{ embedded?: boolean }>()
const families = ref<JobFamily[]>([])
const treeItems = ref<FamilyTreeNode[]>([])
/** 结构树（大类 › 细分，文件夹可展开）/ 列表（草案批量通过） */
const viewMode = ref<'tree' | 'list'>('tree')
const classifying = ref(false)
const classifyingAll = ref(false)
const rollingUp = ref(false)
const currentCode = ref('')
const selected = ref<JobFamily[]>([])
const loading = ref(false)
const generating = ref(false)
const industryDialog = ref(false)
const familyDialog = ref(false)
const industryForm = ref({ code: '', name: '' })
const familyForm = ref({ title: '', level: 2 })

/** el-tree 需要唯一 key：真实节点 `l{level}-{id}`，虚拟「未归类」用固定 key */
function toViewNodes(nodes: FamilyTreeNode[]): TreeViewNode[] {
  return nodes.map((node) => ({
    ...node,
    node_key: node.is_virtual ? '__unassigned__' : `l${node.level}-${node.id ?? node.title}`,
    children: toViewNodes(node.children || []),
  }))
}

const treeData = computed(() => toViewNodes(treeItems.value))
const categoryOptions = computed(() =>
  treeItems.value.filter((n) => !n.is_virtual && n.level === 1 && n.id !== null),
)
const treeSummary = computed(() => {
  const cats = categoryOptions.value.length
  const unassigned = treeItems.value.find((n) => n.is_virtual)?.child_count ?? 0
  const total = treeItems.value.reduce((sum, n) => sum + (n.children?.length ?? 0), 0)
  return { cats, unassigned, total }
})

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
    treeItems.value = []
    return
  }
  loading.value = true
  try {
    const [listRes, treeRes] = await Promise.all([
      listFamilies({ industry_code: currentCode.value }),
      getFamilyTree(currentCode.value),
    ])
    families.value = listRes.items
    treeItems.value = treeRes.items
  } finally {
    loading.value = false
  }
}

/** 把细分岗位族挂到某个大类（parentId 传 null = 移出大类，回到未归类） */
async function moveFamilyToCategory(node: FamilyTreeNode, parentId: number | null) {
  if (node.id === null || node.is_virtual) return
  try {
    await updateFamily(node.id, { parent_id: parentId })
    ElMessage.success(parentId === null ? `「${node.title}」已移出大类` : `「${node.title}」已归入大类`)
    await loadFamilies()
  } catch (err) {
    const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail
    if (detail) ElMessage.error(detail)
  }
}

/** AI 自动把未归类岗位族归到大类下（模型不可用时后端 503 + 可读提示，不伪造） */
async function doAutoClassify() {
  if (!currentCode.value) return
  classifying.value = true
  try {
    const res = await autoClassifyFamilies(currentCode.value)
    treeItems.value = res.tree.items
    ElMessage.success(res.note || '归类完成')
    await loadFamilies()
  } catch (err) {
    const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail
    ElMessage.warning(detail || '自动归类失败，岗位族仍然留在「未归类」，可以手动归入大类')
  } finally {
    classifying.value = false
  }
}

/** 重算当前行业的大类汇总画像（由子细分画像确定性汇总，零 LLM 成本） */
async function doRollup() {
  if (!currentCode.value) return
  rollingUp.value = true
  try {
    const res = await rollupFamilies(currentCode.value)
    const skipped = res.skipped_reasons?.length
      ? `；跳过 ${res.skipped} 个：${res.skipped_reasons.slice(0, 2).join('；')}`
      : ''
    ElMessage.success(`重算完成：${res.rolled}/${res.categories} 个大类已生成汇总画像${skipped}`)
    await loadFamilies()
  } catch (err) {
    const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail
    ElMessage.warning(detail || '重算汇总画像失败，请稍后重试')
  } finally {
    rollingUp.value = false
  }
}

/** 一键处理所有行业：有未归类 → AI 归类；最后统一重算大类汇总画像 */
async function doClassifyAll() {
  classifyingAll.value = true
  try {
    const res = await classifyAllFamilies()
    const failedNames = res.industries
      .filter((item) => item.error)
      .map((item) => item.name || item.industry_code)
    const summary = `新建 ${res.total_created} 个大类、归类 ${res.total_assigned} 个岗位族；重算大类画像 ${res.rollup.rolled}/${res.rollup.categories}`
    if (failedNames.length) {
      ElMessage.warning(
        `${summary}；${failedNames.length} 个行业归类失败（${failedNames.join('、')}），它们保持未归类，可手动重试`,
      )
    } else {
      ElMessage.success(summary)
    }
    await refresh()
  } catch (err) {
    const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail
    ElMessage.warning(detail || '一键归类失败，岗位族保持原样，可稍后重试')
  } finally {
    classifyingAll.value = false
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
    treeItems.value = []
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
    level: familyForm.value.level,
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
            <span class="panel-title">
              {{ currentIndustry?.name || '请选择行业' }}
              <span v-if="viewMode === 'tree' && currentCode" class="tree-sum">
                大类 {{ treeSummary.cats }} · 细分 {{ treeSummary.total }}
                <template v-if="treeSummary.unassigned"> · 未归类 {{ treeSummary.unassigned }}</template>
              </span>
            </span>
            <div class="actions">
              <el-radio-group v-model="viewMode" size="small">
                <el-radio-button value="tree">结构树</el-radio-button>
                <el-radio-button value="list">列表</el-radio-button>
              </el-radio-group>
              <template v-if="viewMode === 'tree'">
                <el-button
                  type="primary"
                  :disabled="!currentCode || treeSummary.unassigned === 0"
                  :loading="classifying"
                  @click="doAutoClassify"
                >
                  AI 归类
                </el-button>
                <el-button
                  :disabled="!currentCode"
                  :loading="rollingUp"
                  @click="doRollup"
                >
                  重算汇总
                </el-button>
                <el-button
                  type="warning"
                  plain
                  :loading="classifyingAll"
                  @click="doClassifyAll"
                >
                  全部归类并汇总
                </el-button>
                <el-button :disabled="!currentCode" @click="familyDialog = true">新增大类</el-button>
              </template>
              <template v-else>
                <el-button type="primary" :disabled="!currentCode" :loading="generating" @click="doGenerate">
                  生成草案
                </el-button>
                <el-button :disabled="!currentCode" @click="familyDialog = true">新增岗位族</el-button>
                <el-button type="success" plain :disabled="!selected.length" @click="approveSelected">
                  批量通过
                </el-button>
              </template>
              <el-button text type="warning" :disabled="!currentCode" @click="toggleIndustry">
                {{ currentIndustry?.is_active ? '停用行业' : '恢复行业' }}
              </el-button>
              <el-button text type="danger" :disabled="!currentCode" @click="removeIndustry">
                删除行业
              </el-button>
            </div>
          </div>
        </template>

        <!-- 结构树：大类（文件夹）› 细分（岗位族），可直接把细分归入大类 -->
        <div v-if="viewMode === 'tree'" v-loading="loading" class="tree-panel">
          <el-tree
            v-if="treeData.length"
            :data="treeData"
            node-key="node_key"
            default-expand-all
            :expand-on-click-node="false"
            class="family-tree"
          >
            <template #default="{ data }">
              <div class="tree-node" :class="{ 'is-virtual': data.is_virtual }">
                <el-icon v-if="data.level === 1" class="node-icon folder">
                  <FolderOpened v-if="data.child_count" />
                  <Folder v-else />
                </el-icon>
                <el-icon v-else class="node-icon doc"><Document /></el-icon>
                <span class="node-title">{{ data.title }}</span>
                <template v-if="data.level === 1">
                  <span class="node-meta">{{ data.child_count }} 个细分</span>
                  <el-tag v-if="data.is_virtual" size="small" type="warning">待归类</el-tag>
                  <el-tag v-else-if="data.profile_count > 0" size="small" type="success">已汇总</el-tag>
                </template>
                <template v-else>
                  <el-tag size="small" :type="data.status === 'approved' ? 'success' : 'info'">
                    {{ data.status === 'approved' ? '已通过' : '草案' }}
                  </el-tag>
                  <el-tag v-if="data.profile_count > 0" size="small" type="success">
                    画像 {{ data.profile_count }}
                  </el-tag>
                  <el-tag v-if="!data.is_active" size="small" type="info">停用</el-tag>
                  <el-select
                    :model-value="data.parent_id"
                    class="move-select"
                    size="small"
                    placeholder="归入大类"
                    clearable
                    @change="(value: number | null) => moveFamilyToCategory(data, value ?? null)"
                  >
                    <el-option
                      v-for="cat in categoryOptions"
                      :key="cat.id!"
                      :label="cat.title"
                      :value="cat.id!"
                    />
                  </el-select>
                </template>
              </div>
            </template>
          </el-tree>
          <el-empty v-else description="这个行业还没有岗位族，切到「列表」新增或生成草案" :image-size="60" />
        </div>

        <el-table
          v-else
          :data="families"
          v-loading="loading"
          stripe
          @selection-change="selected = $event"
        >
          <el-table-column type="selection" width="44" />
          <el-table-column prop="title" label="岗位族" min-width="160" />
          <el-table-column label="类型" width="76">
            <template #default="{ row }">
              <el-tag size="small" :type="row.level === 1 ? 'warning' : 'info'">
                {{ row.level === 1 ? '大类' : '细分' }}
              </el-tag>
            </template>
          </el-table-column>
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

    <el-dialog v-model="familyDialog" title="新增岗位族" width="440px">
      <el-form label-width="80px">
        <el-form-item label="类型">
          <el-radio-group v-model="familyForm.level">
            <el-radio :value="2">细分岗位族</el-radio>
            <el-radio :value="1">大类（文件夹）</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item :label="familyForm.level === 1 ? '大类名' : '岗位名'">
          <el-input
            v-model="familyForm.title"
            :placeholder="familyForm.level === 1 ? '如 前端开发' : '如 Web前端'"
          />
        </el-form-item>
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
  align-items: center;
}
.tree-sum {
  font-weight: 400;
  font-size: 12px;
  color: var(--ink-3);
}
.tree-panel {
  min-height: 120px;
}
.family-tree {
  background: transparent;
  --el-tree-node-hover-bg-color: #f3f6fc;
}
.family-tree :deep(.el-tree-node__content) {
  height: 34px;
  border-radius: 7px;
}
.tree-node {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex: 1;
  padding-right: 8px;
  font-size: 13px;
}
.tree-node.is-virtual .node-title {
  color: #a16207;
}
.node-icon {
  flex: 0 0 auto;
  font-size: 15px;
}
.node-icon.folder {
  color: #e6a23c;
}
.node-icon.doc {
  color: #8a94a6;
}
.node-title {
  color: var(--ink);
  font-weight: 500;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.node-meta {
  font-size: 12px;
  color: var(--ink-3);
}
.move-select {
  width: 128px;
  margin-left: auto;
}
.move-select :deep(.el-select__wrapper) {
  min-height: 24px;
  font-size: 12px;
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
