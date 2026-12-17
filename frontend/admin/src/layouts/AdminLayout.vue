<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessageBox } from 'element-plus'
import { useAuthStore } from '@/stores/auth'
import {
  ArrowDown,
  Briefcase,
  ChatDotRound,
  Connection,
  Cpu,
  Document,
  DocumentChecked,
  Expand,
  Files,
  Fold,
  Odometer,
  OfficeBuilding,
  Setting,
  Upload,
  User,
} from '@element-plus/icons-vue'

const route = useRoute()
const router = useRouter()
const isCollapse = ref(false)
const authStore = useAuthStore()

/**
 * 导航按"我在做什么"分组，而不是按代码模块堆一级菜单。
 * 组内条目少、语义清楚；新增页面先想清楚属于哪一组，再决定要不要独立。
 */
const navSections = [
  {
    title: '概览',
    items: [{ path: '/dashboard', title: '仪表盘', icon: Odometer }],
  },
  {
    title: '数据资产',
    items: [
      { path: '/jobs', title: '岗位管理', icon: Briefcase },
      { path: '/companies', title: '公司导航', icon: OfficeBuilding },
      { path: '/raw-data', title: '原始数据', icon: Document },
      { path: '/import', title: '数据导入', icon: Upload },
    ],
  },
  {
    title: '自动化',
    items: [{ path: '/agent', title: '自动化', icon: Cpu }],
  },
  {
    title: '匹配与交付',
    items: [
      { path: '/matching', title: '匹配管理', icon: Connection },
      { path: '/snapshots', title: '快照管理', icon: Files },
      { path: '/reports', title: '报告管理', icon: DocumentChecked },
    ],
  },
  {
    title: '运营',
    items: [
      { path: '/users', title: '用户管理', icon: User },
      { path: '/chat', title: '对话记录', icon: ChatDotRound },
    ],
  },
  {
    title: '系统',
    items: [{ path: '/system', title: '系统配置', icon: Setting }],
  },
]

const activePath = computed(() => {
  const current = route.path
  const all = navSections.flatMap((section) => section.items)
  // 子页面（如 /agent/tasks/12/board）要高亮它的宿主菜单
  const hit = all
    .filter((item) => current === item.path || current.startsWith(`${item.path}/`))
    .sort((a, b) => b.path.length - a.path.length)[0]
  return hit?.path ?? current
})

const handleLogout = async () => {
  try {
    await ElMessageBox.confirm('确定要退出登录吗？', '提示', {
      confirmButtonText: '确定',
      cancelButtonText: '取消',
      type: 'warning',
    })
    authStore.clearToken()
    router.push('/login')
  } catch {
    // cancelled
  }
}
</script>

<template>
  <div class="shell" :class="{ collapsed: isCollapse }">
    <aside class="rail">
      <div class="brand">
        <!-- 收起后这个 logo 就是"展开导航"的入口；展开时点它也能收起 -->
        <button
          class="brand-btn"
          type="button"
          :title="isCollapse ? '展开导航' : '收起导航'"
          @click="isCollapse = !isCollapse"
        >
          <el-icon size="15"><Odometer /></el-icon>
        </button>
        <!-- 文字不 v-if 卸载：卸载会让它在宽度动画中途"啪"地消失，
             改成透明度过渡，收放时文字是淡出淡入的，不抢镜 -->
        <div class="brand-text">
          <b>求职智能体</b>
          <span class="brand-tag">Admin</span>
        </div>
      </div>

      <nav class="nav">
        <div v-for="section in navSections" :key="section.title" class="nav-group">
          <p class="nav-label">{{ section.title }}</p>
          <!-- 收起后名称靠右侧浮层提示（豆包侧栏同款做法），不再只依赖 title 属性 -->
          <el-tooltip
            v-for="item in section.items"
            :key="item.path"
            :content="item.title"
            placement="right"
            :offset="12"
            :show-after="80"
            :disabled="!isCollapse"
          >
            <router-link
              :to="item.path"
              class="nav-item"
              :class="{ active: activePath === item.path }"
              :title="isCollapse ? undefined : item.title"
            >
              <span class="nav-icon">
                <el-icon size="16"><component :is="item.icon" /></el-icon>
              </span>
              <span class="nav-text">{{ item.title }}</span>
            </router-link>
          </el-tooltip>
        </div>
      </nav>
    </aside>

    <div class="body">
      <header class="topbar">
        <div class="topbar-left">
          <!-- 折叠开关固定在顶栏：侧栏收起后这里变成唯一的入口，不能跟着一起消失 -->
          <button
            class="rail-toggle"
            type="button"
            :title="isCollapse ? '展开导航' : '收起导航'"
            @click="isCollapse = !isCollapse"
          >
            <!-- 两个图标叠着，靠透明度/旋转互换：直接 v-if 换图标会"闪一下" -->
            <span class="toggle-ico" :class="{ folded: isCollapse }">
              <el-icon><Fold /></el-icon>
              <el-icon class="alt"><Expand /></el-icon>
            </span>
          </button>
          <div class="crumbs">
            <router-link to="/dashboard" class="crumb-root">工作台</router-link>
            <span class="sep">›</span>
            <span class="crumb-now">{{ route.meta.title || '页面' }}</span>
          </div>
        </div>
        <div class="topbar-right">
          <el-dropdown @command="handleLogout">
            <span class="user">
              <span class="avatar">{{ (authStore.username || 'A').slice(0, 1).toUpperCase() }}</span>
              <span class="user-name">{{ authStore.username || '管理员' }}</span>
              <el-icon size="11"><ArrowDown /></el-icon>
            </span>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="logout">退出登录</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </header>

      <main class="main">
        <div class="main-inner">
          <router-view />
        </div>
      </main>
    </div>
  </div>
</template>

<style scoped>
.shell {
  display: flex;
  height: 100vh;
  background: var(--canvas);
}

/* ── 左侧导航 ──
 * 收放动画的三条原则（对齐豆包桌面端的做法）：
 *  ① 只有"侧栏边界"在动：图标位置固定不移动，收起时只把右侧文字裁掉并淡出，
 *     不靠 justify-content/padding 变化把图标"挪"到中间 —— 挪动会让每一帧都在重排，最显抖；
 *  ② 一条缓动曲线走到底：cubic-bezier(0.2, 0.8, 0.2, 1)，起步快、尾巴长而柔，200ms；
 *  ③ 文字不 v-if 卸载：收起先快速淡出（不被窄栏裁成半截字），展开等栏宽铺开后再淡入。 */
.rail {
  width: var(--rail);
  flex: 0 0 var(--rail);
  display: flex;
  flex-direction: column;
  background: #fcfdff;
  border-right: 1px solid var(--line);
  transition: width 0.2s cubic-bezier(0.2, 0.8, 0.2, 1),
    flex-basis 0.2s cubic-bezier(0.2, 0.8, 0.2, 1);
  overflow: hidden;
  /* 侧栏内部的布局/绘制不参与外层整页重排，动画更稳 */
  contain: layout paint;
}
.collapsed .rail {
  /* 54 = nav 左右各 8px 内边距 + 条目 10px 内边距 + 18px 图标 → 图标中心正好落在 27px，
     也就是 54 的一半：收起后图标天然居中，不需要任何位移（位移 = 抖动） */
  width: 54px;
  flex-basis: 54px;
}

.brand {
  display: flex;
  align-items: center;
  gap: 9px;
  height: 52px;
  padding: 0 10px 0 14px;
  border-bottom: 1px solid var(--line-2);
  flex: 0 0 auto;
}
.brand-btn {
  display: grid;
  place-items: center;
  width: 26px;
  height: 26px;
  flex: 0 0 26px;
  padding: 0;
  border: none;
  border-radius: 8px;
  background: linear-gradient(140deg, #3b82f6, #2563eb);
  color: #fff;
  cursor: pointer;
  transition: filter 0.15s ease;
}
.brand-btn:hover {
  filter: brightness(1.06);
}
/* 收起时 logo 不挪位置，只让右侧文字淡出 —— 位置固定，边界才显得在"滑" */
.brand-text {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex: 1;
  overflow: hidden;
  opacity: 1;
  transition: opacity 0.16s ease 0.05s;
}
.collapsed .brand-text {
  opacity: 0;
  pointer-events: none;
  transition: opacity 0.12s ease 0s;
}
.brand-text b {
  font-size: 13.5px;
  font-weight: 620;
  letter-spacing: -0.01em;
  color: var(--ink);
  white-space: nowrap;
}
.brand-tag {
  flex: 0 0 auto;
  padding: 1px 5px;
  border: 1px solid var(--line);
  border-radius: 4px;
  font-size: 9.5px;
  font-weight: 500;
  letter-spacing: 0.02em;
  color: var(--ink-3);
  background: #fff;
}

.nav {
  flex: 1;
  overflow-y: auto;
  padding: 10px 8px 12px;
  overscroll-behavior: contain;
}
.nav::-webkit-scrollbar {
  width: 0;
}
.nav-group + .nav-group {
  margin-top: 12px;
}
.nav-label {
  margin: 0 0 3px 9px;
  font-size: 10.5px;
  font-weight: 500;
  letter-spacing: 0.02em;
  color: #a7b2c5;
  max-height: 18px;
  opacity: 1;
  overflow: hidden;
  white-space: nowrap;
  transition: max-height 0.2s cubic-bezier(0.2, 0.8, 0.2, 1), opacity 0.12s ease,
    margin 0.2s cubic-bezier(0.2, 0.8, 0.2, 1);
}
.collapsed .nav-label {
  max-height: 0;
  opacity: 0;
  margin-bottom: 0;
}
.nav-item {
  position: relative;
  display: flex;
  align-items: center;
  gap: 9px;
  height: 34px;
  padding: 0 10px;
  margin-bottom: 1px;
  border-radius: 7px;
  color: #4a5871;
  text-decoration: none;
  font-size: 13px;
  overflow: hidden;
  transition: background-color 0.15s ease, color 0.15s ease;
}
.nav-item:hover {
  background: #f2f5fa;
  color: var(--ink);
}
.nav-item.active {
  background: #eaf1ff;
  color: #1d4ed8;
  font-weight: 560;
}
.nav-item.active :deep(.el-icon) {
  color: #2563eb;
}
.nav-icon {
  display: grid;
  place-items: center;
  width: 18px;
  flex: 0 0 18px;
  height: 18px;
}
.nav-text {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  opacity: 1;
  /* 展开时：等侧栏先铺开（延迟 50ms）再淡入；
     收起时：先快速淡出，避免文字在窄栏里被硬裁一半（见 .collapsed 覆盖） */
  transition: opacity 0.16s ease 0.05s;
}
.collapsed .nav-text {
  opacity: 0;
  pointer-events: none;
  transition: opacity 0.12s ease 0s;
}

.topbar-left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.rail-toggle {
  display: grid;
  place-items: center;
  width: 28px;
  height: 28px;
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

/* ── 顶栏 ── */
.body {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}
.topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: 48px;
  flex: 0 0 48px;
  padding: 0 22px;
  background: rgba(255, 255, 255, 0.9);
  backdrop-filter: saturate(180%) blur(8px);
  border-bottom: 1px solid var(--line);
}
.crumbs {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  color: var(--ink-3);
}
.crumb-root {
  color: var(--ink-3);
  text-decoration: none;
}
.crumb-root:hover {
  color: var(--acc);
}
.sep {
  color: #c3cddd;
  font-size: 12px;
}
.crumb-now {
  color: var(--ink-2);
  font-weight: 500;
}
.topbar-right {
  display: flex;
  align-items: center;
  gap: 10px;
}
.user {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 3px 8px 3px 3px;
  border-radius: 999px;
  cursor: pointer;
  transition: background-color 0.15s ease;
}
.user:hover {
  background: #f2f5fa;
}
.avatar {
  display: grid;
  place-items: center;
  width: 25px;
  height: 25px;
  border-radius: 50%;
  background: #eaf1ff;
  color: #1d4ed8;
  font-size: 11px;
  font-weight: 600;
}
.user-name {
  font-size: 12.5px;
  color: var(--ink-2);
}

/* ── 内容区：点阵底纹，跟 demos 的"蓝图"一致 ── */
.main {
  flex: 1;
  overflow-y: auto;
  padding: 20px 22px 30px;
  background-color: var(--canvas);
  background-image: radial-gradient(rgba(37, 99, 235, 0.05) 1px, transparent 1px);
  background-size: 22px 22px;
}
.main-inner {
  max-width: 1240px;
  margin: 0 auto;
}

/* 系统开了"减少动态效果"就别硬做动画（无障碍） */
@media (prefers-reduced-motion: reduce) {
  .rail,
  .brand,
  .nav-item,
  .nav-label,
  .nav-text,
  .brand-text,
  .toggle-ico .el-icon {
    transition: none !important;
  }
}
</style>
