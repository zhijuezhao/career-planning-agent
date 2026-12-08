<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { GUIDE_STEPS, GUIDE_STEP_MAP } from '@/constants/journey'
import type { GuideStep } from '@/api/journey'
import { useJourneyStore } from '@/stores/journey'
import { useUserStore } from '@/stores/user'
import GuideProgressBar from '@/components/GuideProgressBar.vue'

const route = useRoute()
const router = useRouter()
const journey = useJourneyStore()
const userStore = useUserStore()

const currentStep = computed<GuideStep>(() => (route.meta.guide as GuideStep) ?? 'resume')
const headerText = computed(() => `我在 ${GUIDE_STEP_MAP[currentStep.value].title}`)

function handleLogout(): void {
  userStore.logout()
  journey.clearCache()
  void router.push('/login')
}
</script>

<template>
  <div class="guide-layout">
    <header class="guide-bar">
      <div class="gb-left">
        <router-link :to="{ path: '/welcome', query: { reenter: '1' } }" class="gb-brand"><span class="gb-mark">C</span>CareerAgent</router-link>
        <span class="gb-divider" aria-hidden="true" />
        <div class="gb-crumb">
          <b>{{ headerText }}</b>
        </div>
      </div>
      <div class="gb-right">
        <router-link to="/chat" class="u-btn u-btn--ghost u-btn--sm">AI 对话</router-link>
        <el-dropdown trigger="click">
          <span class="gb-user">{{ userStore.userInfo?.username || '我' }}</span>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item @click="handleLogout">退出登录</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>
    </header>

    <GuideProgressBar :steps="GUIDE_STEPS" :current="currentStep" />

    <main class="guide-content">
      <router-view v-slot="{ Component, route: child }">
        <Transition name="page-slide" mode="out-in">
          <component :is="Component" :key="child.path" />
        </Transition>
      </router-view>
    </main>
  </div>
</template>

<style scoped>
.guide-layout {
  min-height: 100vh;
  display: flex;
  flex-direction: column;
}
.guide-bar {
  position: sticky;
  top: 0;
  z-index: 20;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-4);
  height: var(--topbar-h, 58px);
  padding: 0 26px;
  border-bottom: 1px solid var(--line);
  background: rgba(255, 255, 255, 0.78);
  backdrop-filter: blur(16px);
}
.gb-left {
  display: flex;
  align-items: center;
  gap: 14px;
  min-width: 0;
}
.gb-brand {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 14px;
  font-weight: 650;
  color: var(--ink);
  text-decoration: none;
  white-space: nowrap;
}
.gb-mark {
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
.gb-divider {
  width: 1px;
  height: 18px;
  background: var(--line);
}
.gb-crumb {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
.gb-crumb b {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--ink);
}
.gb-next {
  font-size: 10.5px;
  color: var(--ink-3);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.gb-right {
  display: flex;
  align-items: center;
  gap: 10px;
}
.gb-user {
  cursor: pointer;
  max-width: 160px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12px;
  color: var(--ink-2);
  padding: 6px 10px;
  border-radius: 999px;
  border: 1px solid var(--line);
  background: var(--surface);
}
.guide-content {
  flex: 1;
  width: 100%;
  max-width: 780px;
  margin: 0 auto;
  padding: 30px 24px 28px;
}
.guide-actions {
  position: sticky;
  bottom: 0;
  z-index: 15;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-4);
  width: 100%;
  max-width: 780px;
  margin: 0 auto;
  padding: 14px 24px 18px;
  border-top: 1px solid var(--line);
  background: rgba(250, 251, 253, 0.9);
  backdrop-filter: blur(12px);
}
.action-btns {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  margin-left: auto;
}
.offline-hint {
  margin: 0;
  font-size: 12px;
  color: var(--c-warning);
}

@media (max-width: 760px) {
  .guide-bar {
    padding: 0 14px;
  }
  .gb-divider,
  .gb-next {
    display: none;
  }
  .guide-content {
    padding: 20px 14px;
  }
}
</style>
