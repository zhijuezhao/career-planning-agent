<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import type { UploadInstance } from 'element-plus'
import { UploadFilled } from '@element-plus/icons-vue'
import { profileApi, type UploadParseResult } from '@/api/profile'
import { useJourneyStore } from '@/stores/journey'

/** 解析结果透传 key：/guide/parse 读取同一份 sessionStorage 数据 */
const PARSE_RESULT_KEY = 'guide.parse_result'
/** 与后端 max_upload_size_mb 对齐的前置校验，避免白等一轮往返 */
const MAX_SIZE_MB = 10

/** 上传前的硬性要求（是「要求」不是「状态」，所以不显示通过/失败） */
const CHECKS = [
  { key: '格式', text: 'PDF（.pdf），且是可复制文字的电子版，不是扫描件' },
  { key: '大小', text: `单文件不超过 ${MAX_SIZE_MB}MB` },
  { key: '字段', text: '求职意向、技能、时间范围会被优先抽取' },
  { key: '隐私', text: '仅用于本账号的画像、匹配与报告' },
]

/** 五层画像：与后端 five_layers 同构，仅作说明 */
const LAYERS = [
  { key: 'intention', name: '意向层', hint: '目标行业 / 岗位 / 城市 / 薪资' },
  { key: 'traits', name: '特质层', hint: '性格标签 / 擅长方向 / 价值观' },
  { key: 'practice', name: '实践层', hint: '实习 / 项目 / 竞赛 / 校园经历' },
  { key: 'soft_skills', name: '软技能层', hint: '沟通 / 协作 / 抗压 / 学习' },
  { key: 'hard_skills', name: '硬技能层', hint: '专业技能 / 学历 / 证书' },
]

const router = useRouter()
const journey = useJourneyStore()
const uploadRef = ref<UploadInstance>()

const uploading = ref(false)
/** 解析中的文件名与已用时（S13：长耗时等待必须有明显反馈） */
const uploadingName = ref('')
const elapsedSec = ref(0)
let elapsedTimer: ReturnType<typeof setInterval> | null = null

const elapsedText = computed(() => {
  const m = Math.floor(elapsedSec.value / 60)
  const s = elapsedSec.value % 60
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
})

function startElapsed(): void {
  elapsedSec.value = 0
  stopElapsed()
  elapsedTimer = setInterval(() => { elapsedSec.value += 1 }, 1000)
}

function stopElapsed(): void {
  if (elapsedTimer) {
    clearInterval(elapsedTimer)
    elapsedTimer = null
  }
}

onBeforeUnmount(stopElapsed)

/** 后端仅接受 PDF（扩展名 + %PDF magic + 体积上限均由后端校验） */
function isPdfFile(name: string): boolean {
  return name.toLowerCase().endsWith('.pdf')
}

function cacheParseResult(res: UploadParseResult): void {
  try {
    sessionStorage.setItem(PARSE_RESULT_KEY, JSON.stringify(res))
  } catch {
    // 隐私模式 / 配额不足：缓存失败不阻塞后续流程
  }
}

async function uploadAndGo(
  raw: File,
  options: { force?: boolean; overwrite?: boolean } = {},
): Promise<void> {
  const res = await profileApi.uploadResumeForParse(raw, options)
  cacheParseResult(res)
  try {
    await journey.fetchStatus()
  } catch {
    // 旅程状态刷新失败（离线等）不阻塞跳转
  }
  ElMessage.success(
    options.overwrite
      ? '已覆盖原有简历记录并重新解析，请核对画像'
      : options.force
        ? '已重新解析并新增简历记录，请核对画像'
        : '解析完成，请核对画像',
  )
  router.push('/guide/parse')
}

async function onFile(file: { raw: File }): Promise<void> {
  if (!file?.raw) return
  if (uploading.value) return   // 防重入：解析一次可能要 40s，双击不能发两份
  if (!isPdfFile(file.raw.name)) {
    ElMessage.error('仅支持 PDF 格式')
    uploadRef.value?.clearFiles()
    return
  }
  if (file.raw.size > MAX_SIZE_MB * 1024 * 1024) {
    ElMessage.error(`文件超过 ${MAX_SIZE_MB}MB，请压缩后再上传`)
    uploadRef.value?.clearFiles()
    return
  }
  uploading.value = true
  uploadingName.value = file.raw.name
  startElapsed()
  try {
    try {
      await uploadAndGo(file.raw)
    } catch (e: any) {
      const status = e?.response?.status
      const detail = e?.response?.data?.detail
      // 同一份已解析过的简历：不偷偷复用，也不直接重复烧 LLM；先提示"已有"让用户选择
      if (status === 409 && detail && typeof detail === 'object' && detail.code === 'RESUME_ALREADY_PARSED') {
        const existingId = (detail as { resume_id?: number }).resume_id
        let action: 'new' | 'overwrite' | 'cancel' = 'cancel'
        try {
          await ElMessageBox.confirm(
            `系统检测到这份简历已经解析过${existingId ? `（已有记录 #${existingId}）` : ''}，已保留在「我的简历」中。\n` +
              '「新增一条」：保留旧记录，重新解析并新增一条简历记录；\n' +
              '「覆盖已有」：用本次解析结果覆盖已有记录（解析失败会保留原记录）；\n' +
              '点右上角关闭则取消，什么都不改。',
            '这份简历已有解析记录',
            {
              confirmButtonText: '新增一条',
              cancelButtonText: '覆盖已有',
              type: 'warning',
              distinguishCancelAndClose: true,
            },
          )
          action = 'new'
        } catch (choice) {
          // 点「覆盖已有」按钮 → action='cancel'；点关闭/ESC → 'close'
          action = choice === 'cancel' ? 'overwrite' : 'cancel'
        }
        if (action === 'cancel') {
          ElMessage.info('已取消，原有简历记录不变')
          return
        }
        // 用户明确选择新增或覆盖：重置计时后带对应策略重新上传
        startElapsed()
        await uploadAndGo(file.raw, action === 'overwrite' ? { overwrite: true } : { force: true })
        return
      }
      throw e
    }
  } catch (e: any) {
    // 超时 / 网络中断（没有 response）：后端**仍在解析且会落库**（实测），
    // 所以不能提示"请重试"——那会让用户把同一份简历再传一遍。
    if (!e?.response) {
      ElMessage.warning('等待超时，解析可能仍在后台进行；请 1–2 分钟后到「我的简历」查看，先不要重复上传')
      return
    }
    const status = e.response.status
    const detail = e?.response?.data?.detail
    // 结构化错误（{code, message}）要带出 message；旧式字符串直接展示
    const message = typeof detail === 'string'
      ? detail
      : (detail && typeof detail === 'object' && (detail as { message?: string }).message) ||
        '解析失败，请重试'
    if (status === 409) {
      ElMessage.warning(message || '同一份简历正在解析中，请等待 1–3 分钟后再试')
    } else if (status === 504) {
      ElMessage.error(message || '解析超时，已保留记录；可重试或换一份页数更少的简历')
    } else {
      ElMessage.error(message)
    }
  } finally {
    uploading.value = false
    uploadingName.value = ''
    stopElapsed()
    uploadRef.value?.clearFiles()   // 允许同文件再次选择（否则 change 不触发）
  }
}

/**
 * 「已上传过？→进入业务大厅」
 * 先向后端确认旅程状态：无画像（snapshot_id 为 null = 新用户）→ 弹窗二选一；
 * 已有画像 → 正常进入业务大厅。
 * 弹窗「上传」：停留在本页继续上传；
 * 弹窗「跳过」：直接进入业务大厅主页（/）。
 * 状态获取失败（离线/异常）：不阻塞、不报错，放行进业务大厅。
 */
async function goBusiness(): Promise<void> {
  try {
    await journey.fetchStatus()
  } catch {
    router.push('/')
    return
  }

  if (journey.snapshotId !== null) {
    router.push('/')
    return
  }

  try {
    await ElMessageBox.confirm(
      '系统检查到您还没有生成画像，是先上传还是跳过',
      '提示',
      {
        confirmButtonText: '上传',
        cancelButtonText: '跳过',
        type: 'warning',
        distinguishCancelAndClose: true,
      },
    )
    // 点击「上传」：留在本页继续上传
  } catch (action) {
    if (action === 'cancel') router.push('/')
  }
}
</script>

<template>
  <div class="guide-page">
    <header class="ghead">
      <div>
        <span class="u-kicker">STEP 01 / UPLOAD</span>
        <h2 class="u-h1 gtitle">上传简历</h2>
        <p class="gdesc">
          支持 PDF（含文字层）。系统先做结构抽取，再进入画像解析；解析结果可在下一步逐层核对。
        </p>
      </div>
      <button
        type="button"
        class="u-btn u-btn--sec u-btn--sm"
        @click="router.push({ path: '/welcome', query: { reenter: '1' } })"
      >
        重新选方向
      </button>
    </header>

    <div class="up-grid">
      <section class="u-card up-main">
        <el-upload
          v-if="!uploading"
          ref="uploadRef"
          class="upload-zone"
          drag
          accept=".pdf"
          :auto-upload="false"
          :show-file-list="false"
          :on-change="onFile"
          :disabled="uploading"
        >
          <el-icon class="upload-icon" :size="34"><UploadFilled /></el-icon>
          <div class="upload-text">点击选择，或把简历拖到这里</div>
          <div class="upload-hint">PDF · 单文件 ≤ {{ MAX_SIZE_MB }}MB</div>
        </el-upload>

        <!-- S13：解析等待动画（不确定进度，不伪造百分比） -->
        <div v-else class="parse-stage" role="status" aria-live="polite">
          <div class="parse-visual" aria-hidden="true">
            <span class="scan-ring" />
            <span class="scan-orbit" />
            <span class="scan-dot" />
          </div>
          <div class="parse-copy">
            <div class="parse-top">
              <b>正在解析简历</b>
              <span class="parse-elapsed u-num">{{ elapsedText }}</span>
            </div>
            <div class="parse-bar"><i /></div>
            <p class="parse-file">{{ uploadingName }}</p>
            <p class="parse-sub">正在抽取五层画像并做六维评分，通常需要 1–3 分钟。</p>
            <p class="parse-warn">请保持页面打开；动画持续转动表示仍在处理，不代表卡死。</p>
          </div>
        </div>

        <p v-if="!uploading" class="parse-hint">解析完成后会自动进入下一步。</p>

        <ul v-if="!uploading" class="checks">
          <li v-for="check in CHECKS" :key="check.key">
            <span class="check-key">{{ check.key }}</span>
            <span class="check-text">{{ check.text }}</span>
          </li>
        </ul>
      </section>

      <aside class="u-card u-card-pad up-side">
        <h3 class="u-h3">解析会产出什么</h3>
        <p class="side-note">
          五层画像 + 六维评分。<b>分数不写 0</b>：某一维没有可指认证据时记为「缺维」，不参与加权，避免被误判为能力为零。
        </p>

        <ul class="layer-list">
          <li v-for="(layer, index) in LAYERS" :key="layer.key">
            <span class="layer-idx u-num">{{ String(index + 1).padStart(2, '0') }}</span>
            <span class="layer-name">{{ layer.name }}</span>
            <span class="layer-hint">{{ layer.hint }}</span>
          </li>
        </ul>

        <p class="side-foot">
          已上传过？<a href="/" @click.prevent="goBusiness">进入业务大厅</a>
        </p>
      </aside>
    </div>
  </div>
</template>

<style scoped>
.guide-page {
  display: flex;
  flex-direction: column;
  gap: 20px;
}
.ghead {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}
.gtitle {
  margin: 10px 0 0;
}
.gdesc {
  margin: 10px 0 0;
  max-width: 560px;
  font-size: 13px;
  line-height: 1.9;
  color: var(--ink-2);
}

.up-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.3fr) minmax(0, 0.7fr);
  gap: 16px;
  align-items: start;
}
.up-main {
  padding: 18px;
}

/* 上传区 */
.upload-zone :deep(.el-upload) {
  width: 100%;
}
.upload-zone :deep(.el-upload-dragger) {
  padding: 34px 20px;
  border: 1.5px dashed var(--line);
  border-radius: var(--r-sm);
  background: var(--surface-2);
  transition: border-color 0.2s, background 0.2s;
}
.upload-zone :deep(.el-upload-dragger:hover) {
  border-color: rgba(37, 99, 235, 0.5);
  background: var(--acc-soft);
}
.upload-zone :deep(.el-upload-dragger.is-disabled) {
  background: var(--surface-3);
  cursor: not-allowed;
}
.upload-icon {
  color: var(--acc);
  background: var(--acc-soft);
  border-radius: 12px;
  padding: 10px;
  box-sizing: content-box;
}
.upload-text {
  margin-top: 12px;
  font-size: 13px;
  font-weight: 600;
  color: var(--ink);
}
.upload-hint {
  margin-top: 6px;
  font-size: 10.5px;
  color: var(--ink-3);
}
.parse-hint {
  margin: 12px 0 0;
  font-size: 11px;
  color: var(--ink-3);
}
.parse-hint.is-busy {
  color: var(--acc);
}

/* 要求清单 */
.checks {
  list-style: none;
  margin: 16px 0 0;
  padding: 14px 0 0;
  border-top: 1px solid var(--line-2);
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.checks li {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--ink-2);
}
.check-key {
  flex: none;
  min-width: 34px;
  height: 19px;
  padding: 0 6px;
  border-radius: 5px;
  border: 1px solid var(--line);
  background: var(--surface-2);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 10px;
  color: var(--ink-3);
}
.check-text {
  padding-top: 1px;
}

/* 右侧说明 */
.up-side {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.side-note {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.85;
  color: var(--ink-2);
}
.side-note b {
  color: var(--ink);
}
.layer-list {
  list-style: none;
  margin: 0;
  padding: 12px 0 0;
  border-top: 1px solid var(--line-2);
  display: flex;
  flex-direction: column;
  gap: 9px;
}
.layer-list li {
  display: flex;
  align-items: baseline;
  gap: 8px;
  font-size: 11px;
  color: var(--ink-2);
}
.layer-idx {
  font-size: 10px;
  color: var(--acc);
}
.layer-name {
  flex: none;
  width: 52px;
  font-weight: 600;
  color: var(--ink);
}
.layer-hint {
  font-size: 10.5px;
  color: var(--ink-3);
}
.side-foot {
  margin: auto 0 0;
  padding-top: 12px;
  border-top: 1px solid var(--line-2);
  font-size: 11px;
  color: var(--ink-3);
}
.side-foot a {
  color: var(--acc);
  text-decoration: none;
  font-weight: 600;
}

@media (max-width: 900px) {
  .up-grid {
    grid-template-columns: 1fr;
  }
  .ghead {
    flex-direction: column;
  }
}
/* ── S13：解析等待动画（不确定进度，不伪造百分比） ── */
.parse-stage {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 20px;
  border: 1px solid rgba(37, 99, 235, 0.28);
  border-radius: 14px;
  background: linear-gradient(180deg, rgba(37, 99, 235, 0.07), rgba(37, 99, 235, 0.02));
}
.parse-visual {
  position: relative;
  flex: none;
  width: 78px;
  height: 78px;
  display: grid;
  place-items: center;
}
.scan-ring {
  position: absolute;
  inset: 0;
  border-radius: 50%;
  background: conic-gradient(
    from 0deg,
    rgba(37, 99, 235, 0) 0deg,
    rgba(37, 99, 235, 0.18) 140deg,
    var(--acc) 300deg,
    rgba(37, 99, 235, 0) 360deg
  );
  -webkit-mask: radial-gradient(farthest-side, transparent calc(100% - 6px), #000 calc(100% - 6px));
  mask: radial-gradient(farthest-side, transparent calc(100% - 6px), #000 calc(100% - 6px));
  animation: parse-spin 1.1s linear infinite;
}
.scan-orbit {
  position: absolute;
  inset: 12px;
  border-radius: 50%;
  border: 1px dashed rgba(37, 99, 235, 0.35);
  animation: parse-pulse 2s ease-in-out infinite;
}
.scan-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--acc);
  box-shadow: 0 0 0 6px rgba(37, 99, 235, 0.12);
  animation: parse-pulse 1.4s ease-in-out infinite;
}
.parse-copy {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 7px;
}
.parse-top {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
}
.parse-top b {
  font-size: 13.5px;
  color: var(--ink);
}
.parse-elapsed {
  font-size: 12px;
  color: var(--acc);
}
.parse-bar {
  height: 6px;
  border-radius: 3px;
  background: var(--line-2);
  overflow: hidden;
}
.parse-bar i {
  display: block;
  width: 42%;
  height: 100%;
  border-radius: 3px;
  background: linear-gradient(90deg, rgba(37, 99, 235, 0.45), var(--acc));
  animation: parse-slide 1.5s ease-in-out infinite;
}
.parse-file {
  margin: 0;
  font-size: 10.5px;
  color: var(--ink-2);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.parse-sub {
  margin: 0;
  font-size: 10.5px;
  color: var(--ink-3);
}
.parse-warn {
  margin: 0;
  font-size: 9.5px;
  color: var(--ink-3);
}
@keyframes parse-spin {
  to {
    transform: rotate(360deg);
  }
}
@keyframes parse-slide {
  0% {
    transform: translateX(-110%);
  }
  100% {
    transform: translateX(250%);
  }
}
@keyframes parse-pulse {
  0%,
  100% {
    opacity: 0.45;
    transform: scale(0.96);
  }
  50% {
    opacity: 1;
    transform: scale(1.04);
  }
}
@media (prefers-reduced-motion: reduce) {
  .scan-ring,
  .scan-orbit,
  .scan-dot,
  .parse-bar i {
    animation-duration: 3s;
  }
}
</style>
