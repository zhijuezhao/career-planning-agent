<script setup lang="ts">
/**
 * 全站背景层：点阵 + 三个柔光斑 + 两条缓慢流动的曲线。
 * 只在视觉上存在：`pointer-events: none`，`aria-hidden`，不参与布局。
 * 层叠由 global.css 的 `#app > :not(.app-bg)` 规则保证内容始终在它之上。
 */
</script>

<template>
  <div class="app-bg" aria-hidden="true">
    <div class="app-bg__dots" />
    <div class="app-bg__glow app-bg__glow--1" />
    <div class="app-bg__glow app-bg__glow--2" />
    <div class="app-bg__glow app-bg__glow--3" />
    <svg class="app-bg__flow" viewBox="0 0 1440 900" preserveAspectRatio="none">
      <defs>
        <linearGradient id="app-bg-flow-a" x1="0" x2="1">
          <stop offset="0" stop-color="#2563eb" stop-opacity="0" />
          <stop offset="0.36" stop-color="#2563eb" stop-opacity="0.4" />
          <stop offset="0.74" stop-color="#60a5fa" stop-opacity="0.28" />
          <stop offset="1" stop-color="#84cc16" stop-opacity="0" />
        </linearGradient>
        <linearGradient id="app-bg-flow-b" x1="0" x2="1">
          <stop offset="0" stop-color="#84cc16" stop-opacity="0" />
          <stop offset="0.42" stop-color="#38bdf8" stop-opacity="0.24" />
          <stop offset="1" stop-color="#2563eb" stop-opacity="0" />
        </linearGradient>
      </defs>
      <path
        class="app-bg__path"
        stroke="url(#app-bg-flow-a)"
        d="M-40 500 C 240 380 430 600 720 460 S 1120 300 1480 396"
      />
      <path
        class="app-bg__path app-bg__path--b"
        stroke="url(#app-bg-flow-b)"
        d="M-40 700 C 260 760 540 560 840 660 S 1180 720 1480 620"
      />
    </svg>
  </div>
</template>

<style scoped>
.app-bg {
  position: fixed;
  inset: 0;
  z-index: 0;
  overflow: hidden;
  pointer-events: none;
}

.app-bg__dots {
  position: absolute;
  inset: 0;
  background-image: radial-gradient(rgba(37, 99, 235, 0.14) 1px, transparent 1px);
  background-size: 24px 24px;
  -webkit-mask-image: radial-gradient(ellipse 86% 74% at 50% 42%, #000 24%, transparent 88%);
  mask-image: radial-gradient(ellipse 86% 74% at 50% 42%, #000 24%, transparent 88%);
}

.app-bg__glow {
  position: absolute;
  border-radius: 50%;
  filter: blur(90px);
  opacity: 0.5;
}
.app-bg__glow--1 {
  width: 620px;
  height: 520px;
  left: -8%;
  top: -12%;
  background: radial-gradient(circle, rgba(37, 99, 235, 0.2), transparent 66%);
}
.app-bg__glow--2 {
  width: 620px;
  height: 520px;
  right: -10%;
  top: 2%;
  background: radial-gradient(circle, rgba(56, 189, 248, 0.14), transparent 68%);
}
.app-bg__glow--3 {
  width: 700px;
  height: 520px;
  left: 26%;
  bottom: -44%;
  background: radial-gradient(circle, rgba(132, 204, 22, 0.1), transparent 70%);
}

.app-bg__flow {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
}

.app-bg__path {
  fill: none;
  stroke-width: 1.1;
  stroke-dasharray: 6 10;
  opacity: 0.5;
  animation: app-bg-dash 24s linear infinite;
}
.app-bg__path--b {
  opacity: 0.36;
  animation-duration: 32s;
  animation-direction: reverse;
}

@keyframes app-bg-dash {
  to {
    stroke-dashoffset: -1400;
  }
}

@media (prefers-reduced-motion: reduce) {
  .app-bg__path {
    animation: none;
  }
}

@media (max-width: 760px) {
  .app-bg__glow {
    filter: blur(64px);
    opacity: 0.4;
  }
}
</style>
