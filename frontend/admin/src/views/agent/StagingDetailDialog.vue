<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { getStaging, type StagingDetail } from '@/api/industry'

const props = defineProps<{ modelValue: boolean; stagingId: number | null }>()
const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'decision', action: 'approve' | 'reject', id: number): void
}>()

const row = ref<StagingDetail | null>(null)
const loading = ref(false)
const failed = ref('')

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value),
})

const statusText: Record<string, string> = {
  staged: '待审核',
  accepted: '已通过',
  rejected: '已拒绝',
}
const statusType: Record<string, string> = {
  staged: 'warning',
  accepted: 'success',
  rejected: 'danger',
}

async function load(id: number | null) {
  if (!id) {
    row.value = null
    return
  }
  loading.value = true
  failed.value = ''
  try {
    row.value = await getStaging(id)
  } catch {
    failed.value = '这条样本读不到（可能已被删除或接口异常）'
    row.value = null
  } finally {
    loading.value = false
  }
}

watch(
  () => [props.stagingId, props.modelValue] as const,
  ([id, open]) => {
    if (open) load(id)
  },
  { immediate: true },
)

function decide(action: 'approve' | 'reject') {
  if (!row.value) return
  emit('decision', action, row.value.id)
}

function pick(source: Record<string, unknown> | null | undefined, keys: string[]) {
  if (!source) return ''
  for (const key of keys) {
    const value = source[key]
    if (value !== undefined && value !== null && String(value).trim()) return String(value)
  }
  return ''
}
</script>

<template>
  <el-dialog v-model="visible" title="采集样本详情" width="760px" class="staging-dialog" append-to-body>
    <div v-loading="loading" class="body">
      <div v-if="failed" class="failed">{{ failed }}</div>
      <template v-else-if="row">
        <div class="head">
          <div class="head-main">
            <h3>{{ row.title || '（无岗位名）' }}</h3>
            <p>
              <span>{{ row.company || '未写公司' }}</span>
              <span class="dot">·</span>
              <span>{{ row.city || '不限城市' }}</span>
              <span class="dot">·</span>
              <span>{{ row.salary || '薪资未写' }}</span>
            </p>
          </div>
          <div class="head-tags">
            <el-tag :type="(statusType[row.status] as any) || 'info'" effect="light">
              {{ statusText[row.status] || row.status }}
            </el-tag>
            <el-tag v-if="row.quality_grade" type="info" effect="plain">
              质量 {{ row.quality_grade }} 级
            </el-tag>
          </div>
        </div>

        <el-alert
          v-if="row.status === 'rejected'"
          type="error"
          :closable="false"
          show-icon
          class="reject-alert"
          :title="`采集闸门拒收：${row.reject_reason || row.reject_code || '未写原因'}`"
          description="如果你判断这条岗位确实合规，可以直接通过——人工判断优先，不会被闸门再改判。"
        />

        <div class="grid">
          <div class="cell">
            <label>来源网站</label>
            <span>{{ row.source_domain || '—' }}</span>
          </div>
          <div class="cell">
            <label>行业</label>
            <span>{{ row.industry || row.industry_code || '—' }}</span>
          </div>
          <div class="cell">
            <label>用工类型</label>
            <span>{{ row.employment_type || '—' }}</span>
          </div>
          <div class="cell">
            <label>发布时间</label>
            <span>{{ row.posted_at ? new Date(row.posted_at).toLocaleString() : '—' }}</span>
          </div>
          <div class="cell">
            <label>采集时间</label>
            <span>{{ new Date(row.created_at).toLocaleString() }}</span>
          </div>
          <div class="cell">
            <label>月薪区间</label>
            <span>
              {{
                row.salary_min_monthly || row.salary_max_monthly
                  ? `${row.salary_min_monthly ?? '?'} - ${row.salary_max_monthly ?? '?'} 元`
                  : '—'
              }}
            </span>
          </div>
        </div>

        <div class="cell full">
          <label>原始链接（点击核对来源）</label>
          <a :href="row.source_url" target="_blank" rel="noreferrer" class="link">
            {{ row.source_url }}
          </a>
        </div>

        <section class="prose">
          <h4>岗位描述</h4>
          <p v-if="row.description">{{ row.description }}</p>
          <p v-else class="empty">这条样本没有描述正文</p>
        </section>

        <section v-if="row.requirements" class="prose">
          <h4>任职要求</h4>
          <p>{{ row.requirements }}</p>
        </section>

        <section v-if="pick(row.raw_payload, ['url', 'job_url', 'link'])" class="prose">
          <h4>原始数据里的链接</h4>
          <p class="mono">{{ pick(row.raw_payload, ['url', 'job_url', 'link']) }}</p>
        </section>
      </template>
      <el-empty v-else description="没有选中样本" />
    </div>

    <template #footer>
      <el-button @click="visible = false">关闭</el-button>
      <el-button
        v-if="row && row.status !== 'rejected'"
        type="danger"
        plain
        @click="decide('reject')"
      >
        拒绝这条
      </el-button>
      <el-button v-if="row && row.status === 'staged'" type="success" @click="decide('approve')">
        通过并入正式库
      </el-button>
      <el-button v-else-if="row && row.status === 'rejected'" type="primary" @click="decide('approve')">
        人工改判通过
      </el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.body {
  min-height: 180px;
}
.failed {
  padding: 14px;
  border-radius: 9px;
  background: #fff6f6;
  border: 1px solid #f6d9d9;
  color: #9a4a4a;
  font-size: 12.5px;
}
.head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}
.head-main h3 {
  margin: 0 0 6px;
  font-size: 17px;
  font-weight: 650;
  color: var(--ink);
}
.head-main p {
  margin: 0;
  font-size: 12.5px;
  color: var(--ink-2);
}
.head-main .dot {
  margin: 0 6px;
  color: #c6d0de;
}
.head-tags {
  display: flex;
  gap: 6px;
  flex-shrink: 0;
}
.reject-alert {
  margin-top: 12px;
}
.grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px 14px;
  margin-top: 14px;
  padding: 14px;
  border: 1px solid var(--line-2);
  border-radius: 10px;
  background: var(--surface-3, #f8fafc);
}
.cell label {
  display: block;
  font-size: 11.5px;
  color: var(--ink-3);
  margin-bottom: 3px;
}
.cell span {
  font-size: 12.5px;
  color: var(--ink);
  word-break: break-all;
}
.cell.full {
  margin-top: 10px;
}
.link {
  font-size: 12.5px;
  color: var(--acc);
  word-break: break-all;
  text-decoration: none;
}
.link:hover {
  text-decoration: underline;
}
.prose {
  margin-top: 16px;
}
.prose h4 {
  margin: 0 0 8px;
  font-size: 13px;
  font-weight: 600;
  color: var(--ink);
}
.prose p {
  margin: 0;
  padding: 12px 14px;
  max-height: 240px;
  overflow: auto;
  border: 1px solid var(--line-2);
  border-radius: 9px;
  background: #fff;
  font-size: 12.5px;
  line-height: 1.85;
  color: var(--ink-2);
  white-space: pre-wrap;
  word-break: break-word;
}
.prose p.empty {
  color: var(--ink-3);
}
.mono {
  font-family: var(--mono);
  font-size: 11.5px;
}
</style>