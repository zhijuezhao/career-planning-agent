<script setup lang="ts">
/**
 * 业务区外壳：可收放的文字侧栏（200 / 54px）+ 48px 面包屑顶栏 + 内容出口。
 *
 * 侧栏收放的口径与管理端一致：
 *  ① 只让侧栏边界动，图标位置固定（收起后 54px 的一半 = 8 + 10 + 9，天然居中）；
 *  ② 一条缓动走到底 cubic-bezier(.2,.8,.2,1) / 200ms；
 *  ③ 文字不 v-if 卸载，靠透明度淡入淡出（收起先淡出，展开等栏宽铺开再淡入）。
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useUserStore } from '@/stores/user'
import { useJourneyStore } from '@/stores/journey'
import {
  DataBoard,
  Briefcase,
  Notebook,
  ChatDotRound,
  Document,
  User,
  ArrowDown,
  Fold,
  Expand,
} from '@element-plus/icons-vue'

interface NavItem {
  path: string
  label: string
  icon: typeof DataBoard
}

const NAV: NavItem[] = [
  { path: '/', label: '业务大厅', icon: DataBoard },
  { path: '/jobs', label: '岗位库', icon: Briefcase },
  { path: '/career', label: '职业报告', icon: Notebook },
  { path: '/chat', label: 'AI 对话', icon: ChatDotRound },
  { path: '/resume', label: '我的简历', icon: Document },
  { path: '/me', label: '个人中心', icon: User },
]

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()
const journey = useJourneyStore()

/** 侧栏收放状态：默认展开，和顶栏的折叠按钮双向同步 */
const isCollapse = ref(false)

function isActive(p: string): boolean {
  return p === '/' ? route.path === '/' : route.path.startsWith(p)
}

const crumb = computed(() => (route.meta.title as string | undefined) ?? '业务大厅')
const userName = computed(() => userStore.userInfo?.username || '')
const userInitial = computed(() => (userName.value || '我').slice(0, 1).toUpperCase())

function goToGuide(): void {
  journey.setGuideStep('resume')
  void router.push('/guide/resume')
}

/** 品牌 logo：回到欢迎页重选方向（带 reenter，绕过已看过欢迎页的归位守卫） */
function goWelcome(): void {
  void router.push({ path: '/welcome', query: { reenter: '1' } })
}

function handleLogout(): void {
  userStore.logout()
  journey.clearCache()
  void router.push('/login')
}

onMounted(async () => {
  try {
    await journey.fetchStatus()
  } catch {
    /* 离线/401 等：徽标降级不显示，不阻塞布局渲染 */
  }
})
</script>

<template>
  <div class="business-shell" :class="{ collapsed: isCollapse }">
    <aside class="rail">
      <!-- 收起后这个 logo 就是"展开导航"的入口；展开时点它也能收起 -->
      <div class="rail-brand">
        <button
          class="rail-mark-btn"
          type="button"
          :title="isCollapse ? '展开导航' : '收起导航'"
          @click="isCollapse = !isCollapse"
        >
          <span class="rail-mark">C</span>
        </button>
        <button class="rail-brand-text" type="button" title="返回欢迎页" @click="goWelcome">
          <b>CareerAgent</b>
        </button>
      </div>

      <nav class="rail-nav" aria-label="业务区导航">
        <!-- 收起后名称靠右侧浮层提示（与管理端同款做法），不再只靠 title 属性 -->
        <el-tooltip
          v-for="n in NAV"
          :key="n.path"
          :content="n.label"
          placement="right"
          :offset="12"
          :show-after="80"
          :disabled="!isCollapse"
        >
          <router-link
            :to="n.path"
            class="rail-item"
            :class="{ active: isActive(n.path) }"
            :title="isCollapse ? undefined : n.label"
          >
            <span class="rail-ico">
              <el-icon :size="18"><component :is="n.icon" /></el-icon>
            </span>
            <em class="rail-label">{{ n.label }}</em>
            <span
              v-if="n.path === '/career' && journey.reportVersions > 0"
              class="rail-badge"
            >{{ journey.reportVersions }}</span>
            <i
              v-if="n.path === '/career' && journey.reportVersions > 0"
              class="rail-dot"
              aria-hidden="true"
            />
          </router-link>
        </el-tooltip>
      </nav>

      <div class="rail-promo">
        <b>画像有更新？</b>
        <span>重新引导会生成新快照。</span>
        <button type="button" @click="goToGuide">去重新引导</button>
      </div>

      <div class="rail-foot">
        <el-dropdown trigger="click" :placement="isCollapse ? 'right-end' : 'top-start'">
          <span class="rail-user" :title="isCollapse ? (userName || '未登录') : undefined">
            <span class="rail-av">{{ userInitial }}</span>
            <span class="rail-user-text">
              <b>{{ userName || '未登录' }}</b>
              <span>{{ journey.reportVersions > 0 ? `${journey.reportVersions} 版报告` : '尚未生成报告' }}</span>
            </span>
            <el-icon class="rail-user-caret" :size="11"><ArrowDown /></el-icon>
          </span>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item disabled>{{ userName || '未登录' }}</el-dropdown-item>
              <el-dropdown-item @click="handleLogout">退出登录</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>
    </aside>

    <div class="stage">
      <header class="topbar">
        <div class="topbar-left">
          <!-- 折叠开关固定在顶栏：侧栏收起后这里是常驻入口，不跟着一起消失 -->
          <button
            class="rail-toggle"
            type="button"
            :title="isCollapse ? '展开导航' : '收起导航'"
            @click="isCollapse = !isCollapse"
          >
            <!-- 两个图标叠着靠旋转/透明度互换，避免 v-if 换图标时"闪一下" -->
            <span class="toggle-ico" :class="{ folded: isCollapse }">
              <el-icon><Fold /></el-icon>
              <el-icon class="alt"><Expand /></el-icon>
            </span>
          </button>
          <div class="crumb">
            <b>业务大厅</b>
            <span class="sep" aria-hidden="true">›</span>
            <b>{{ crumb }}</b>
          </div>
        </div>
        <div class="topbar-right">
          <span v-if="journey.snapshotId" class="pill">
            <i aria-hidden="true" />画像快照 #{{ journey.snapshotId }}
          </span>
          <button type="button" class="ghost-btn" @click="goToGuide">重新引导</button>
        </div>
      </header>

      <main class="main">
        <div class="main-inner">
          <router-view v-slot="{ Component, route: child }">
            <Transition name="page-slide" mode="out-in">
              <!-- 只保活对话页：切走后 SSE 继续，回来时消息/输入不丢（B27） -->
              <KeepAlive include="ChatView">
                <component :is="Component" :key="child.path" />
              </KeepAlive>
            </Transition>
          </router-view>
        </div>
      </main>
    </div>
  </div>
</template>

<style scoped>
.business-shell {
  display: flex;
  min-height: 100vh;
  background: var(--bg-page);
}

/* ── 侧栏：只有边界在动，图标零位移 ── */
.rail {
  position: sticky;
  top: 0;
  flex: 0 0 var(--rail);
  width: var(--rail);
  height: 100vh;
  display: flex;
  flex-direction: column;
  border-right: 1px solid var(--line);
  background: rgba(255, 255, 255, 0.82);
  backdrop-filter: blur(18px);
  overflow: hidden;
  /* 侧栏内部布局/绘制不参与外层重排，动画更稳 */
  contain: layout paint;
  transition: width 0.2s cubic-bezier(0.2, 0.8, 0.2, 1),
    flex-basis 0.2s cubic-bezier(0.2, 0.8, 0.2, 1);
}
.collapsed .rail {
  /* 54 = 左右 8 内边距 + 条目 10 内边距 + 9 半个图标，图标中心正好 27 = 54/2 */
  width: var(--rail-collapsed);
  flex-basis: var(--rail-collapsed);
}

.rail-brand {
  display: flex;
  align-items: center;
  gap: 9px;
  height: 52px;
  padding: 0 10px 0 14px;
  border-bottom: 1px solid var(--line-2);
  flex: 0 0 auto;
}
.rail-mark-btn {
  display: grid;
  place-items: center;
  width: 26px;
  height: 26px;
  flex: 0 0 26px;
  padding: 0;
  border: 0;
  border-radius: 8px;
  background: none;
  cursor: pointer;
}
.rail-mark-btn:hover .rail-mark {
  filter: brightness(1.06);
}
.rail-mark {
  display: grid;
  place-items: center;
  width: 26px;
  height: 26px;
  border-radius: 8px;
  color: #fff;
  font-size: 12.5px;
  font-weight: 700;
  background: linear-gradient(135deg, var(--acc), var(--acc-fill));
  box-shadow: 0 6px 16px -8px var(--acc);
  transition: filter 0.15s ease;
}
.rail-brand-text {
  min-width: 0;
  flex: 1;
  padding: 0;
  border: 0;
  background: none;
  text-align: left;
  cursor: pointer;
  opacity: 1;
  overflow: hidden;
  transition: opacity 0.16s ease 0.05s;
}
.rail-brand-text b {
  font-size: 13.5px;
  font-weight: 650;
  letter-spacing: -0.01em;
  color: var(--ink);
  white-space: nowrap;
}
.collapsed .rail-brand-text {
  opacity: 0;
  pointer-events: none;
  transition: opacity 0.12s ease 0s;
}

.rail-nav {
  display: flex;
  flex-direction: column;
  gap: 1px;
  flex: 1;
  padding: 10px 8px 12px;
  overflow-y: auto;
  overscroll-behavior: contain;
}
.rail-nav::-webkit-scrollbar {
  width: 0;
}

.rail-item {
  position: relative;
  display: flex;
  align-items: center;
  gap: 9px;
  height: 34px;
  padding: 0 10px;
  border-radius: 7px;
  font-size: 13px;
  color: #4a5871;
  text-decoration: none;
  overflow: hidden;
  transition: background-color 0.15s ease, color 0.15s ease;
}
.rail-item:hover {
  background: var(--surface-3);
  color: var(--ink);
}
.rail-item.active {
  background: var(--acc-soft);
  color: var(--acc);
  font-weight: 560;
}
.rail-item.active .rail-ico {
  color: var(--acc);
}
.rail-ico {
  display: grid;
  place-items: center;
  width: 18px;
  flex: 0 0 18px;
  height: 18px;
  color: var(--ink-3);
}
.rail-label {
  font-style: normal;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  opacity: 1;
  /* 展开：等侧栏铺开后再淡入；收起：先快速淡出，避免在窄栏里被裁成半截字 */
  transition: opacity 0.16s ease 0.05s;
}
.collapsed .rail-label {
  opacity: 0;
  pointer-events: none;
  transition: opacity 0.12s ease 0s;
}

/* 版本角标：展开时显示数字，收起时退化成右上角的小圆点 */
.rail-badge {
  margin-left: auto;
  min-width: 18px;
  height: 18px;
  padding: 0 5px;
  border-radius: 6px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: var(--acc);
  color: #fff;
  font-size: 10px;
  font-weight: 650;
}
.collapsed .rail-badge {
  opacity: 0;
}
.rail-dot {
  position: absolute;
  top: 6px;
  right: 7px;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--acc);
  opacity: 0;
  transition: opacity 0.12s ease;
}
.collapsed .rail-dot {
  opacity: 1;
}

/* 推广卡：收起时整块收掉（高度一起过渡，不留空白） */
.rail-promo {
  margin: 0 14px 4px;
  padding: 13px 13px 12px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface);
  max-height: 150px;
  opacity: 1;
  overflow: hidden;
  transition: max-height 0.2s cubic-bezier(0.2, 0.8, 0.2, 1), opacity 0.14s ease,
    margin 0.2s cubic-bezier(0.2, 0.8, 0.2, 1), padding 0.2s cubic-bezier(0.2, 0.8, 0.2, 1);
}
.collapsed .rail-promo {
  max-height: 0;
  opacity: 0;
  margin: 0;
  padding: 0;
  border-color: transparent;
  pointer-events: none;
}
.rail-promo b {
  display: block;
  font-size: 11.5px;
  color: var(--ink);
  white-space: nowrap;
}
.rail-promo span {
  display: block;
  margin-top: 5px;
  font-size: 10.5px;
  line-height: 1.7;
  color: var(--ink-3);
}
.rail-promo button {
  margin-top: 10px;
  width: 100%;
  height: 28px;
  border: 0;
  border-radius: var(--r-xs);
  background: var(--acc-soft);
  color: var(--acc);
  font-family: inherit;
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
}

.rail-foot {
  padding: 12px 8px 14px;
  border-top: 1px solid var(--line-2);
}
.rail-user {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 4px 6px;
  border-radius: 8px;
  cursor: pointer;
  overflow: hidden;
  transition: background-color 0.15s ease;
}
.rail-user:hover {
  background: var(--surface-3);
}
.rail-av {
  display: grid;
  place-items: center;
  flex: 0 0 28px;
  width: 28px;
  height: 28px;
  border-radius: 50%;
  background: linear-gradient(135deg, var(--acc), var(--acc-fill));
  color: #fff;
  font-size: 11.5px;
  font-weight: 650;
}
.rail-user-text {
  min-width: 0;
  flex: 1;
  opacity: 1;
  transition: opacity 0.16s ease 0.05s;
}
.rail-user-text b {
  display: block;
  font-size: 12px;
  font-weight: 600;
  color: var(--ink);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.rail-user-text span {
  display: block;
  margin-top: 1px;
  font-size: 10px;
  color: var(--ink-3);
  white-space: nowrap;
}
.rail-user-caret {
  color: var(--ink-3);
  opacity: 1;
  transition: opacity 0.12s ease;
}
.collapsed .rail-user-text,
.collapsed .rail-user-caret {
  opacity: 0;
  pointer-events: none;
  transition: opacity 0.12s ease 0s;
}

/* ── 主区 ── */
.stage {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}
.topbar {
  position: sticky;
  top: 0;
  z-index: 20;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  height: var(--topbar-h);
  flex: 0 0 var(--topbar-h);
  padding: 0 22px;
  border-bottom: 1px solid var(--line);
  background: rgba(255, 255, 255, 0.86);
  backdrop-filter: saturate(180%) blur(10px);
}
.topbar-left {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}
.rail-toggle {
  display: grid;
  place-items: center;
  width: 28px;
  height: 28px;
  flex: none;
  border: 1px solid var(--line);
  border-radius: 7px;
  background: #fff;
  color: var(--ink-2);
  cursor: pointer;
  transition: background-color 0.15s ease, color 0.15s ease, border-color 0.15s ease;
}
.rail-toggle:hover {
  background: var(--acc-soft);
  border-color: #c9dcff;
  color: var(--acc);
}
.toggle-ico {
  position: relative;
  display: grid;
  place-items: center;
  width: 16px;
  height: 16px;
  font-size: 16px;
}
.toggle-ico .el-icon {
  grid-area: 1 / 1;
  transition: opacity 0.18s ease, transform 0.24s cubic-bezier(0.4, 0, 0.2, 1);
}
.toggle-ico .alt {
  opacity: 0;
  transform: rotate(-90deg) scale(0.8);
}
.toggle-ico.folded > .el-icon:first-child {
  opacity: 0;
  transform: rotate(90deg) scale(0.8);
}
.toggle-ico.folded > .alt {
  opacity: 1;
  transform: none;
}

.crumb {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  color: var(--ink-3);
  white-space: nowrap;
  overflow: hidden;
}
.crumb b {
  font-weight: 500;
  color: var(--ink-3);
}
.crumb b:last-child {
  color: var(--ink-2);
  font-weight: 600;
}
.crumb .sep {
  color: #c3cddd;
  font-size: 12px;
}
.topbar-right {
  display: flex;
  align-items: center;
  gap: 8px;
}
.pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 26px;
  padding: 0 10px;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: var(--surface);
  font-size: 11.5px;
  color: var(--ink-2);
}
.pill i {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--ok);
}
.ghost-btn {
  height: 26px;
  padding: 0 11px;
  border: 1px solid var(--line);
  border-radius: 7px;
  background: var(--surface);
  color: var(--ink-2);
  font-family: inherit;
  font-size: 11.5px;
  cursor: pointer;
  transition: color 0.15s ease, border-color 0.15s ease;
}
.ghost-btn:hover {
  color: var(--acc);
  border-color: #c9dcff;
}

.main {
  flex: 1;
  min-width: 0;
  padding: 22px 22px 30px;
}
.main-inner {
  max-width: var(--content-max);
  margin: 0 auto;
}

@media (max-width: 1080px) {
  .rail,
  .collapsed .rail {
    width: 60px;
    flex-basis: 60px;
  }
  .rail-brand {
    padding: 0 0 0 17px;
  }
  .rail-brand-text,
  .rail-label,
  .rail-badge,
  .rail-user-text,
  .rail-user-caret {
    opacity: 0;
    pointer-events: none;
  }
  .rail-dot {
    opacity: 1;
  }
  .rail-promo {
    max-height: 0;
    opacity: 0;
    margin: 0;
    padding: 0;
    border-color: transparent;
  }
  .main {
    padding: 18px 14px 30px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .rail,
  .rail-promo,
  .rail-label,
  .rail-brand-text,
  .rail-user-text,
  .toggle-ico .el-icon {
    transition: none !important;
  }
}
</style>