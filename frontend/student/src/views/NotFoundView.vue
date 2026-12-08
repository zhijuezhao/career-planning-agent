<script setup lang="ts">
import { useRouter } from 'vue-router'

const router = useRouter()
</script>

<template>
  <div class="notfound">
    <div class="u-card nf-card">
      <span class="u-kicker">404 / NOT FOUND</span>
      <h1 class="nf-title">这个页面不存在</h1>
      <p class="nf-desc">链接可能写错了，或者页面已经迁移。可以从下面两个入口继续。</p>
      <div class="nf-actions">
        <button type="button" class="u-btn u-btn--pri u-btn--sm" @click="router.push('/')">回到业务大厅</button>
        <button type="button" class="u-btn u-btn--sec u-btn--sm" @click="router.push('/welcome')">回到欢迎页</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.notfound {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 100vh;
  padding: 24px;
}
.nf-card {
  width: 440px;
  max-width: 100%;
  padding: 30px 28px 26px;
  text-align: left;
}
.nf-title {
  margin: 12px 0 0;
  font-size: 24px;
  font-weight: 700;
  letter-spacing: -0.02em;
  color: var(--ink);
}
.nf-desc {
  margin: 10px 0 0;
  font-size: 12.5px;
  line-height: 1.9;
  color: var(--ink-2);
}
.nf-actions {
  display: flex;
  gap: 8px;
  margin-top: 20px;
}
</style>
