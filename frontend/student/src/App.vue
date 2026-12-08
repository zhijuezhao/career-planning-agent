<script setup lang="ts">
import { onMounted } from 'vue'
import AppBackground from '@/components/AppBackground.vue'
import { useUserStore } from '@/stores/user'

const userStore = useUserStore()

// 刷新后 userInfo 只有 sessionStorage 缓存兜底；有 token 时再向后端对齐一次
onMounted(() => {
  void userStore.fetchUserInfo()
})
</script>

<template>
  <AppBackground />
  <router-view />
</template>
