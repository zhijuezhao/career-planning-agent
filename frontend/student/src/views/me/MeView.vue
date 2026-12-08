<script setup lang="ts">
/**
 * 个人中心（S9，D2）
 * - 基本信息：来自 /auth/me（userStore）
 * - 画像档案：快照列表（与业务大厅同一份数据），可跳转 /resume 查看完整画像
 * - 偏好：欢迎页抽中的行业方向（仅本设备 localStorage），可清除
 * 这里不做「偏好开关」——后端没有对应字段，开关只会是装饰。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Files, Refresh } from '@element-plus/icons-vue'
import { profileApi, type SnapshotSummary } from '@/api/profile'
import { reportApi, type ReportRecord } from '@/api/report'
import { useUserStore } from '@/stores/user'
import { useJourneyStore } from '@/stores/journey'

type TabKey = 'base' | 'snapshots' | 'prefs'

const TABS: { key: TabKey; label: string }[] = [
  { key: 'base', label: '基本信息' },
  { key: 'snapshots', label: '画像档案' },
  { key: 'prefs', label: '偏好设置' },
]

const router = useRouter()
const userStore = useUserStore()
const journey = useJourneyStore()

const loading = ref(true)
const snapshots = ref<SnapshotSummary[]>([])
const reports = ref<ReportRecord[]>([])
const activeTab = ref<TabKey>('base')

const user = computed(() => userStore.userInfo)
const displayName = computed(() => user.value?.username || '未登录')
const initial = computed(() => displayName.value.slice(0, 1).toUpperCase())

function formatDateTime(value: string | null | undefined): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return String(value)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

function shortSerial(serial: string | null | undefined): string {
  return serial ? String(serial).slice(0, 8) : '—'
}

async function loadProfile(): Promise<void> {
  loading.value = true
  try {
    if (!userStore.userInfo) await userStore.fetchUserInfo()
    const [snapRes, repRes] = await Promise.allSettled([
      profileApi.getSnapshots(),
      reportApi.getRecords(),
    ])
    snapshots.value = snapRes.status === 'fulfilled' ? snapRes.value : []
    reports.value = repRes.status === 'fulfilled' ? repRes.value : []
    try {
      await journey.fetchStatus()
    } catch {
      /* 离线忽略 */
    }
  } finally {
    loading.value = false
  }
}

onMounted(() => { void loadProfile() })

function goResume(): void {
  void router.push('/resume')
}

function goGuide(): void {
  journey.setGuideStep('resume')
  void router.push('/guide/resume')
}

function clearIndustryPref(): void {
  journey.setIndustryPref('')
  journey.setLevelPref('')
  ElMessage.success('已清除本设备的方向偏好')
}
</script>

<template>
  <div class="me-page">
    <header class="ghead">
      <div>
        <span class="u-kicker">PROFILE</span>
        <h2 class="u-h1 gtitle">个人中心</h2>
        <p class="gdesc">账号信息、画像档案与本设备的偏好都在这里。</p>
      </div>
      <button type="button" class="u-btn u-btn--sec u-btn--sm" @click="goGuide">重新引导</button>
    </header>

    <div v-if="loading" class="state-box">
      <el-icon class="is-loading" :size="24"><Refresh /></el-icon>
      <p class="state-text">正在加载个人信息…</p>
    </div>

    <div v-else class="me-grid">
      <aside class="u-card profile-card">
        <div class="avatar">{{ initial }}</div>
        <h3 class="profile-name">{{ displayName }}</h3>
        <p class="profile-sub">{{ user?.role === 'admin' ? '管理员账号' : '学生账号' }}</p>

        <div class="profile-rows">
          <div><span>邮箱</span><b>{{ user?.email || '未填写' }}</b></div>
          <div><span>手机</span><b>{{ user?.phone || '未填写' }}</b></div>
          <div><span>注册时间</span><b>{{ formatDateTime(user?.created_at) }}</b></div>
          <div><span>画像快照</span><b>{{ snapshots.length }} 个</b></div>
          <div><span>报告版本</span><b>{{ reports.length }} 版</b></div>
        </div>

        <button type="button" class="u-btn u-btn--sec u-btn--sm profile-cta" @click="goResume">
          查看我的简历
        </button>
      </aside>

      <section class="u-card u-card-pad me-main">
        <div class="tabs-row" role="tablist">
          <button
            v-for="tab in TABS"
            :key="tab.key"
            type="button"
            role="tab"
            class="u-chip"
            :class="{ 'is-on': activeTab === tab.key }"
            :aria-selected="activeTab === tab.key"
            @click="activeTab = tab.key"
          >
            {{ tab.label }}
          </button>
        </div>

        <!-- 基本信息 -->
        <div v-if="activeTab === 'base'" class="tab-pane">
          <div class="kv-grid">
            <div><span>用户名</span><b>{{ user?.username || '—' }}</b></div>
            <div><span>角色</span><b>{{ user?.role || '—' }}</b></div>
            <div><span>账号状态</span><b>{{ user?.status === 1 ? '正常' : '停用' }}</b></div>
            <div><span>邮箱</span><b>{{ user?.email || '未填写' }}</b></div>
          </div>
          <p class="pane-note">
            账号信息目前不支持在学端修改；如需改密码或邮箱，请联系管理员。
          </p>
          <div class="pane-actions">
            <button type="button" class="u-btn u-btn--sec u-btn--sm" @click="goGuide">重新解析简历</button>
          </div>
        </div>

        <!-- 画像档案 -->
        <div v-else-if="activeTab === 'snapshots'" class="tab-pane">
          <ul v-if="snapshots.length" class="archive-list">
            <li v-for="snap in snapshots" :key="snap.id" class="archive-item">
              <span class="archive-mark" aria-hidden="true" />
              <div class="archive-main">
                <b>快照 #{{ snap.id }} · {{ shortSerial(snap.serial_no) }}</b>
                <span>{{ formatDateTime(snap.created_at) }}{{ snap.description ? ` · ${snap.description}` : '' }}</span>
              </div>
              <button type="button" class="u-btn u-btn--ghost u-btn--sm" @click="goResume">查看画像</button>
            </li>
          </ul>
          <div v-else class="pane-empty">
            <el-icon :size="18"><Files /></el-icon>
            <p>还没有快照，先走一遍引导。</p>
            <button type="button" class="u-btn u-btn--pri u-btn--sm" @click="goGuide">去上传简历</button>
          </div>
          <p class="pane-note">报告版本在同名页「职业报告」里查看与导出。</p>
        </div>

        <!-- 偏好 -->
        <div v-else class="tab-pane">
          <div class="pref-row">
            <div class="pref-text">
              <b>行业方向偏好</b>
              <span>欢迎页抽中的行业牌；岗位库会默认按它筛选。只保存在当前设备。</span>
            </div>
            <span class="u-tag" :class="journey.industryPref ? 'u-tag--acc' : 'u-tag--muted'">
              {{ journey.industryPref || '未选择' }}
            </span>
          </div>
          <div class="pref-row">
            <div class="pref-text">
              <b>岗位层级偏好</b>
              <span>欢迎页抽中的层级牌（初级/中级/高级）；岗位库会默认按它筛选。</span>
            </div>
            <span class="u-tag" :class="journey.levelPref ? 'u-tag--acc' : 'u-tag--muted'">
              {{ journey.levelPref || '未选择' }}
            </span>
          </div>
          <div class="pref-row">
            <div class="pref-text">
              <b>报告与快照</b>
              <span>报告版本：{{ reports.length }} 版；画像快照：{{ snapshots.length }} 个。</span>
            </div>
            <span class="u-tag">{{ reports.length ? `最新 v${reports[0].version}` : '暂无' }}</span>
          </div>

          <div class="pane-actions">
            <button
              type="button"
              class="u-btn u-btn--sec u-btn--sm"
              :disabled="!journey.industryPref && !journey.levelPref"
              @click="clearIndustryPref"
            >
              清除方向偏好
            </button>
          </div>
          <p class="pane-note">其余偏好（通知、紧凑视图等）后端没有对应字段，暂不提供。</p>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.me-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.ghead {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}
.gtitle {
  margin: 8px 0 0;
}
.gdesc {
  margin: 8px 0 0;
  font-size: 13px;
  color: var(--ink-2);
}
.state-box {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 12px;
  min-height: 240px;
  color: var(--ink-3);
}
.state-text {
  margin: 0;
  font-size: 12px;
}

.me-grid {
  display: grid;
  grid-template-columns: minmax(0, 0.8fr) minmax(0, 1.6fr);
  gap: 14px;
  align-items: start;
}

/* 左：档案卡 */
.profile-card {
  padding: 22px 20px 18px;
  text-align: center;
}
.avatar {
  width: 64px;
  height: 64px;
  margin: 0 auto 12px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #fff;
  font-size: 20px;
  font-weight: 700;
  background: linear-gradient(135deg, var(--acc), var(--acc-fill));
  box-shadow: 0 10px 24px -12px var(--acc);
}
.profile-name {
  margin: 0;
  font-size: 15px;
  font-weight: 650;
  color: var(--ink);
}
.profile-sub {
  margin: 5px 0 0;
  font-size: 10.5px;
  color: var(--ink-3);
}
.profile-rows {
  margin-top: 16px;
  display: flex;
  flex-direction: column;
  text-align: left;
}
.profile-rows div {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 0;
  border-bottom: 1px solid var(--line-2);
  font-size: 10.5px;
  color: var(--ink-3);
}
.profile-rows div:last-child {
  border-bottom: none;
}
.profile-rows b {
  font-weight: 600;
  color: var(--ink-2);
  text-align: right;
  word-break: break-all;
}
.profile-cta {
  width: 100%;
  margin-top: 14px;
}

/* 右：tab 卡 */
.me-main {
  min-height: 320px;
}
.tabs-row {
  display: flex;
  gap: 6px;
  margin-bottom: 6px;
}
.tab-pane {
  padding-top: 10px;
}
.kv-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
}
.kv-grid div {
  padding: 10px 12px;
  border: 1px solid var(--line-2);
  border-radius: var(--r-sm);
  background: var(--surface-2);
}
.kv-grid span {
  display: block;
  font-size: 9.5px;
  color: var(--ink-3);
}
.kv-grid b {
  display: block;
  margin-top: 5px;
  font-size: 12px;
  font-weight: 600;
  color: var(--ink);
  word-break: break-all;
}

.pane-note {
  margin: 12px 0 0;
  font-size: 10.5px;
  line-height: 1.8;
  color: var(--ink-3);
}
.pane-actions {
  display: flex;
  gap: 8px;
  margin-top: 12px;
}

/* 档案列表 */
.archive-list {
  list-style: none;
  margin: 0;
  padding: 0;
}
.archive-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 0;
  border-bottom: 1px solid var(--line-2);
}
.archive-item:last-child {
  border-bottom: none;
}
.archive-mark {
  flex: none;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--acc);
}
.archive-main {
  flex: 1;
  min-width: 0;
}
.archive-main b {
  display: block;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--ink);
}
.archive-main span {
  display: block;
  margin-top: 2px;
  font-size: 9.5px;
  color: var(--ink-3);
}
.pane-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  padding: 30px 0;
  color: var(--ink-3);
  font-size: 11px;
}
.pane-empty p {
  margin: 0;
}

/* 偏好 */
.pref-row {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 12px 0;
  border-bottom: 1px solid var(--line-2);
}
.pref-row:last-of-type {
  border-bottom: none;
}
.pref-text {
  flex: 1;
  min-width: 0;
}
.pref-text b {
  display: block;
  font-size: 12px;
  font-weight: 600;
  color: var(--ink);
}
.pref-text span {
  display: block;
  margin-top: 3px;
  font-size: 10.5px;
  line-height: 1.7;
  color: var(--ink-3);
}

@media (max-width: 1080px) {
  .me-grid {
    grid-template-columns: 1fr;
  }
}
@media (max-width: 760px) {
  .ghead {
    flex-direction: column;
  }
  .kv-grid {
    grid-template-columns: 1fr;
  }
}
</style>
