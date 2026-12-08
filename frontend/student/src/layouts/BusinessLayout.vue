<script setup lang="ts">
/**
 * 业务区外壳：236px 文字侧栏 + 58px 面包屑顶栏 + 内容出口
 * 侧栏导航对应 demo 的 rail；报告项带版本徽标（journey.reportVersions）。
 * 个人中心（/me）第 6 项；「我的简历」（/resume，画像档案）第 5 项。
 */
import { computed, onMounted } from 'vue'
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
  <div class="business-shell">
    <aside class="rail">
      <div
        class="rail-brand"
        role="button"
        tabindex="0"
        title="返回欢迎页"
        @click="goWelcome"
        @keydown.enter="goWelcome"
      >
        <span class="rail-mark">C</span>
        <b>CareerAgent</b>
      </div>

      <nav class="rail-nav" aria-label="业务区导航">
        <router-link
          v-for="n in NAV"
          :key="n.path"
          :to="n.path"
          class="rail-item"
          :class="{ active: isActive(n.path) }"
        >
          <el-icon class="rail-ico" :size="16"><component :is="n.icon" /></el-icon>
          <em>{{ n.label }}</em>
          <span
            v-if="n.path === '/career' && journey.reportVersions > 0"
            class="rail-badge"
          >{{ journey.reportVersions }}</span>
        </router-link>
      </nav>

      <div class="rail-promo">
        <b>画像有更新？</b>
        <span>重新走一遍引导会生成新的快照与报告版本。</span>
        <button type="button" @click="goToGuide">去重新引导</button>
      </div>

      <div class="rail-foot">
        <el-dropdown trigger="click" placement="right-end">
          <span class="rail-user">
            <span class="rail-av">{{ userInitial }}</span>
            <span class="rail-user-text">
              <b>{{ userName || '未登录' }}</b>
              <span>{{ journey.reportVersions > 0 ? `${journey.reportVersions} 版报告` : '尚未生成报告' }}</span>
            </span>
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
        <div class="crumb">
          <b>业务大厅</b>
          <span class="sep" aria-hidden="true">/</span>
          <b>{{ crumb }}</b>
        </div>
        <div class="topbar-right">
          <span v-if="journey.snapshotId" class="pill">
            <i aria-hidden="true" />画像快照 #{{ journey.snapshotId }}
          </span>
          <button type="button" class="ghost-btn" @click="goToGuide">重新引导</button>
        </div>
      </header>

      <main class="main">
        <router-view v-slot="{ Component, route: child }">
          <Transition name="page-slide" mode="out-in">
            <!-- 只保活对话页：切走后 SSE 继续，回来时消息/输入不丢（B27） -->
            <KeepAlive include="ChatView">
              <component :is="Component" :key="child.path" />
            </KeepAlive>
          </Transition>
        </router-view>
      </main>
    </div>
  </div>
</template>

<style scoped>
.business-shell {
  display: flex;
  min-height: 100vh;
}

/* 侧栏 */
.rail {
  position: sticky;
  top: 0;
  flex: none;
  width: var(--rail, 236px);
  height: 100vh;
  padding: 20px 14px 16px;
  display: flex;
  flex-direction: column;
  border-right: 1px solid var(--line);
  background: rgba(255, 255, 255, 0.72);
  backdrop-filter: blur(18px);
}
.rail-brand {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 2px 8px 20px;
  font-size: 14px;
  font-weight: 650;
  color: var(--ink);
  cursor: pointer;
}
.rail-mark {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  border-radius: 8px;
  color: #fff;
  font-size: 12px;
  font-weight: 700;
  background: linear-gradient(135deg, var(--acc), var(--acc-fill));
  box-shadow: 0 6px 16px -6px var(--acc);
}
.rail-nav {
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.rail-item {
  position: relative;
  display: flex;
  align-items: center;
  gap: 10px;
  height: 40px;
  padding: 0 10px;
  border-radius: var(--r-sm);
  font-size: 12.5px;
  color: var(--ink-2);
  text-decoration: none;
  transition: background 0.18s, color 0.18s;
}
.rail-item em {
  font-style: normal;
}
.rail-item:hover {
  background: var(--line-2);
  color: var(--ink);
}
.rail-item.active {
  background: var(--surface);
  color: var(--ink);
  font-weight: 600;
  box-shadow: 0 1px 2px rgba(16, 24, 40, 0.06), 0 4px 12px -8px rgba(16, 24, 40, 0.3);
}
.rail-item.active::before {
  content: '';
  position: absolute;
  left: -14px;
  top: 9px;
  bottom: 9px;
  width: 3px;
  border-radius: 3px;
  background: var(--acc);
}
.rail-ico {
  color: var(--ink-3);
}
.rail-item.active .rail-ico {
  color: var(--acc);
}
.rail-badge {
  margin-left: auto;
  min-width: 17px;
  height: 17px;
  padding: 0 4px;
  border-radius: 5px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: var(--acc);
  color: #fff;
  font-size: 9.5px;
  font-weight: 650;
}

.rail-promo {
  margin-top: 18px;
  padding: 14px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface);
}
.rail-promo b {
  display: block;
  font-size: 11.5px;
  color: var(--ink);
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
  margin-top: auto;
  padding-top: 14px;
  border-top: 1px solid var(--line);
}
.rail-user {
  display: flex;
  align-items: center;
  gap: 9px;
  cursor: pointer;
}
.rail-av {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: none;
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
}
.rail-user-text b {
  display: block;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--ink);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.rail-user-text span {
  display: block;
  margin-top: 2px;
  font-size: 10px;
  color: var(--ink-3);
}

/* 主区 */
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
  gap: 12px;
  height: var(--topbar-h, 58px);
  padding: 0 26px;
  border-bottom: 1px solid var(--line);
  background: rgba(255, 255, 255, 0.78);
  backdrop-filter: blur(16px);
}
.crumb {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 11.5px;
  color: var(--ink-3);
}
.crumb b {
  font-weight: 600;
  color: var(--ink);
}
.crumb .sep {
  color: var(--line);
}
.topbar-right {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 8px;
}
.pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 28px;
  padding: 0 10px;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: var(--surface);
  font-size: 11px;
  color: var(--ink-2);
}
.pill i {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--ok);
}
.ghost-btn {
  height: 28px;
  padding: 0 11px;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: var(--surface);
  color: var(--ink-2);
  font-family: inherit;
  font-size: 11px;
  cursor: pointer;
}
.ghost-btn:hover {
  color: var(--acc);
  border-color: rgba(37, 99, 235, 0.4);
}
.main {
  flex: 1;
  padding: 26px 26px 60px;
}

@media (max-width: 1080px) {
  .rail {
    width: 76px;
    padding: 20px 8px 16px;
    align-items: center;
  }
  .rail-brand {
    padding: 2px 0 18px;
  }
  .rail-brand b,
  .rail-item em,
  .rail-promo,
  .rail-user-text {
    display: none;
  }
  .rail-item {
    justify-content: center;
    padding: 0;
    width: 40px;
  }
  .rail-item.active::before {
    left: -8px;
  }
  .rail-badge {
    position: absolute;
    top: 3px;
    right: 2px;
    margin: 0;
  }
  .rail-foot {
    width: 100%;
    display: flex;
    justify-content: center;
  }
  .main {
    padding: 20px 16px 40px;
  }
}
</style>
