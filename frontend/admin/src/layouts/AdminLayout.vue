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
  Setting,
  Upload,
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
      { path: '/users', title: '用户管理', icon: 'User' as never },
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
        <div class="brand-mark">
          <el-icon size="17"><Odometer /></el-icon>
        </div>
        <div v-if="!isCollapse" class="brand-text">
          <b>求职智能体</b>
          <span>管理台</span>
        </div>
      </div>

      <nav class="nav">
        <div v-for="section in navSections" :key="section.title" class="nav-group">
          <p v-if="!isCollapse" class="nav-label">{{ section.title }}</p>
          <router-link
            v-for="item in section.items"
            :key="item.path"
            :to="item.path"
            class="nav-item"
            :class="{ active: activePath === item.path }"
            :title="item.title"
          >
            <el-icon size="17"><component :is="item.icon" /></el-icon>
            <span v-if="!isCollapse" class="nav-text">{{ item.title }}</span>
          </router-link>
        </div>
      </nav>

      <div class="rail-foot">
        <button class="collapse-btn" type="button" @click="isCollapse = !isCollapse">
          <el-icon size="16">
            <Fold v-if="!isCollapse" />
            <Expand v-else />
          </el-icon>
        </button>
      </div>
    </aside>

    <div class="body">
      <header class="topbar">
        <div class="crumbs">
          <router-link to="/dashboard" class="crumb-root">首页</router-link>
          <span class="sep">/</span>
          <span class="crumb-now">{{ route.meta.title || '页面' }}</span>
        </div>
        <el-dropdown @command="handleLogout">
          <span class="user">
            <span class="avatar">{{ (authStore.username || 'A').slice(0, 1).toUpperCase() }}</span>
            <span class="user-name">{{ authStore.username || '管理员' }}</span>
            <el-icon size="12"><ArrowDown /></el-icon>
          </span>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="logout">退出登录</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </header>

      <main class="main">
        <router-view />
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

/* ── 左侧导航 ── */
.rail {
  width: var(--rail);
  flex: 0 0 var(--rail);
  display: flex;
  flex-direction: column;
  background: #fff;
  border-right: 1px solid var(--line);
  transition: width 0.22s ease, flex-basis 0.22s ease;
  overflow: hidden;
}
.collapsed .rail {
  width: 64px;
  flex-basis: 64px;
}

.brand {
  display: flex;
  align-items: center;
  gap: 10px;
  height: 60px;
  padding: 0 16px;
  border-bottom: 1px solid var(--line-2);
}
.brand-mark {
  display: grid;
  place-items: center;
  width: 30px;
  height: 30px;
  border-radius: 9px;
  background: linear-gradient(135deg, var(--acc), #60a5fa);
  color: #fff;
  box-shadow: 0 6px 16px -10px rgba(37, 99, 235, 0.9);
  flex: 0 0 30px;
}
.brand-text {
  display: flex;
  flex-direction: column;
  line-height: 1.15;
  overflow: hidden;
}
.brand-text b {
  font-size: 14px;
  font-weight: 650;
  color: var(--ink);
  white-space: nowrap;
}
.brand-text span {
  font-size: 11px;
  color: var(--ink-3);
  letter-spacing: 0.06em;
}

.nav {
  flex: 1;
  overflow-y: auto;
  padding: 12px 10px 8px;
}
.nav::-webkit-scrollbar {
  width: 0;
}
.nav-group + .nav-group {
  margin-top: 14px;
}
.nav-label {
  margin: 0 0 6px 10px;
  font-size: 10.5px;
  font-weight: 600;
  letter-spacing: 0.12em;
  color: var(--ink-3);
  text-transform: uppercase;
}
.nav-item {
  position: relative;
  display: flex;
  align-items: center;
  gap: 10px;
  height: 38px;
  padding: 0 10px;
  margin-bottom: 2px;
  border-radius: var(--r);
  color: var(--ink-2);
  text-decoration: none;
  font-size: 13.5px;
  transition: background-color 0.15s ease, color 0.15s ease;
}
.collapsed .nav-item {
  justify-content: center;
  padding: 0;
}
.nav-item:hover {
  background: var(--line-2);
  color: var(--ink);
}
.nav-item.active {
  background: var(--acc-soft);
  color: var(--acc);
  font-weight: 600;
}
.nav-item.active::before {
  content: '';
  position: absolute;
  left: -10px;
  top: 9px;
  bottom: 9px;
  width: 3px;
  border-radius: 0 3px 3px 0;
  background: var(--acc);
}
.nav-text {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.rail-foot {
  padding: 10px;
  border-top: 1px solid var(--line-2);
}
.collapse-btn {
  display: grid;
  place-items: center;
  width: 100%;
  height: 32px;
  border: none;
  border-radius: var(--r-sm);
  background: transparent;
  color: var(--ink-3);
  cursor: pointer;
}
.collapse-btn:hover {
  background: var(--line-2);
  color: var(--ink-2);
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
  height: 56px;
  padding: 0 24px;
  background: rgba(255, 255, 255, 0.86);
  backdrop-filter: saturate(180%) blur(8px);
  border-bottom: 1px solid var(--line);
}
.crumbs {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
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
  color: var(--line);
}
.crumb-now {
  color: var(--ink);
  font-weight: 500;
}
.user {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 4px 8px 4px 4px;
  border-radius: 999px;
  cursor: pointer;
  transition: background-color 0.15s ease;
}
.user:hover {
  background: var(--line-2);
}
.avatar {
  display: grid;
  place-items: center;
  width: 28px;
  height: 28px;
  border-radius: 50%;
  background: linear-gradient(135deg, #2563eb, #60a5fa);
  color: #fff;
  font-size: 12px;
  font-weight: 600;
}
.user-name {
  font-size: 13px;
  color: var(--ink-2);
}

/* ── 内容区：点阵底纹，跟 demos 的"蓝图"一致 ── */
.main {
  flex: 1;
  overflow-y: auto;
  padding: 22px 24px 32px;
  background-color: var(--canvas);
  background-image: radial-gradient(rgba(37, 99, 235, 0.055) 1px, transparent 1px);
  background-size: 22px 22px;
}
</style>
