# 学生端阶段 B「设计底座」实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 为学生端搭建设计底座 —— 设计 Token 落地（含 display 字体）、新路由骨架 + 守卫、Pinia `journey` store（接入 `GET /journey/status` + `journey.v1.*` 缓存）、旅程布局 JourneyLayout + Stepper + 阶段切换过渡，使阶段 C 页面可在统一底座上逐个落地。

**Architecture:** 阶段 B 只做「骨架 + 状态源 + 布局」，不做任何业务成果页（阶段 C）。全部旅程页路由以「父路由 `/` → JourneyLayout，子路由用绝对路径挂载」的方式嵌套，未实现的阶段页用统一占位壳承担，保证阶段 C 逐个替换占位页时路由/守卫/布局零改动。`GET /journey/status` 是唯一阶段真相，由 `journey` store 拉取并缓存；已登录访问 `/login` `/register` `/start` 及一切未知路径，一律按后端 stage 重定向到当前阶段页。Transition 用现成 `page-slide`（`--duration-fast`），本阶段零新动效。

**Tech Stack:** Vue 3.5 + TypeScript + Vite 8 + Element Plus 2.14 + Pinia 4 + vue-router 4.6。验证全靠 `vue-tsc -b` + `vite build` + `npm run dev` 浏览器走查（学生端无测试框架，spec §9 第 6 条即此验证方式）。

**Spec:** `docs/superpowers/specs/2026-09-11-frontend-refactor-design.md`（权威设计文档，§3.2/§3.3/§4.1/§4.2/§8 阶段 B 范围；本计划从该 spec 论证，执行者需同时阅读两者）。

## Global Constraints

- **路由结构**：`/` 为顶层父路由、`component: JourneyLayout`，7 个阶段页 + `/chat` 作为**绝对路径子路由**（vue-router 4 支持嵌套绝对路径，父组件随子路由渲染）；`/start`、`/login`、`/register` 为独立顶层路由。
- **阶段集合**：`journey_stage ∈ { start, upload, parsing, jobs, matching, career, report, done }`；Stepper 只渲染 7 节点 `upload→parsing→jobs→matching→career→report→总览`，`start` 不占节点。
- **阶段元信息**：集中在 `src/constants/journey.ts` 的 `STAGE_META`（stage → label/title/route/stepperIndex），守卫与布局只从 `STAGE_META` 读"下一阶段/路由"，不做路由白名单。
- **权威阶段真相**：`GET /journey/status` 返回 `{ stage, resume_id?, profile_id?, match_id?, path_id?, plan_id?, report_id? }`；401 时按登出处理（清 token → `/login`）。
- **缓存 key 前缀**：`journey.v1.`（以 `.` 结尾），登出清除；后端失败时读缓存降级渲染并显示「离线缓存」提示。
- **已登录重定向**：访问 `/login` `/register` `/start` 或任意未知路径 → 按后端 stage 重定向到 `STAGE_META[stage].route`；未登录访问需登录页 → `/login?redirect=<原路径>`，登录后回跳。
- **Token 单一来源**：`src/api/auth.ts` 导出 `setToken(token)` / `getToken()`（唯一读取点）；`request.ts` 401 拦截改读 `getToken()`，仅当进程 token 等于已存 token 才清除（防登出后新 token 被误删）；`stores/user.ts` 的 `login/register/logout` 全部经由 `setToken/getToken`，文件内不再直接 `localStorage.getItem('access_token')`。
- **全部使用既有 CSS 类 / Token**：无新增动效类名；可用类：`page-slide`、`hover-lift`、`press-effect`、`animate-fade-in-up`、`animate-scale-in`；Token 一律 `--space-*`/`--radius-*`/`--shadow-*`/`--duration-*`/`--ease-*`/`--c-*`；禁止散落硬编码色值（#fff 用于纯色文字/点缀除外，沿用现有 `color: #fff` 惯例）。
- **接口形状**（来自已读现存 api 模块，后端已核实）：`authApi.login → TokenResponse{access_token, token_type}`；`authApi.register → UserInfo`（注册接口不签发 token）；`authApi.getMe → UserInfo`；`GET /journey/status → JourneyStatusResponse`。
- **类型约束**：`stage` 字段类型为 `JourneyStage = 'start'|'upload'|'parsing'|'jobs'|'matching'|'career'|'report'|'done'`；`STAGE_META[stage].stepperIndex` 为 `number`（`start=0`，`upload=1` … `done=7`）；`getToken()` 返回 `string`（未登录为空串）。
- **文案**：阶段标题、描述、Stepper 节点标签**逐字**使用计划给定文案；顶栏「下一步」区文案用「下一步：Y」。
- **删除/替换**：Task 4 起删除 `src/layouts/DefaultLayout.vue`（唯一引用在 router，随 router 重写消失）；`src/views/home/HomeView.vue` 整体替换为重定向页（不再保留原仪表盘模板）；阶段 C 旧占位视图（`views/jobs/JobsView.vue` 等）本阶段不动、不参与路由，阶段 C 再清理。
- **HomeView 重定向**：按 `useRoute().name === 'Home'` → `/dashboard`、`=== 'Chat'` → `/chat`；模板仅一句「跳转中…」，不引用任何原仪表盘 API。

---

## File Structure

**新建文件：**
| 文件 | 职责 |
|------|------|
| `frontend/student/src/api/journey.ts` | `JourneyStage` 联合、`JourneyStatusResponse`、`journeyApi.getStatus()` |
| `frontend/student/src/constants/journey.ts` | `STAGE_META`（stage → label/title/route/stepperIndex）|
| `frontend/student/src/stores/journey.ts` | Pinia store：`fetchStatus()`、缓存读写/清除、离线降级、`setStage` |
| `frontend/student/src/router/guards.ts` | `registerGuards(router)`：登录态/guestOnly/未知路径/stage 定位 |
| `frontend/student/src/components/JourneyStepper.vue` | 7 节点 Stepper（✓/●/🔒，纯展示，状态由父传入）|
| `frontend/student/src/components/JourneyStageShell.vue` | 占位阶段壳（hero 标题 + 描述 + 空态卡）|
| `frontend/student/src/layouts/JourneyLayout.vue` | 顶层布局（顶栏 我在X/下一步Y + Stepper + ≤720px 内容 + 底部推进区）|
| `frontend/student/src/views/journey/StartView.vue` | `/start` 开场页 |
| `frontend/student/src/views/journey/UploadView.vue` | `/upload` 占位页 |
| `frontend/student/src/views/journey/ParsingView.vue` | `/parsing` 占位页 |
| `frontend/student/src/views/journey/JobsView.vue` | `/jobs` 占位页 |
| `frontend/student/src/views/journey/MatchingView.vue` | `/matching` 占位页 |
| `frontend/student/src/views/journey/CareerView.vue` | `/career` 占位页 |
| `frontend/student/src/views/journey/ReportView.vue` | `/report` 占位页 |
| `frontend/student/src/views/journey/DashboardView.vue` | `/dashboard` 占位页 |

**修改文件：**
| 文件 | 改动 |
|------|------|
| `frontend/student/src/styles/variables.css` | 新增 `--font-display`、`--space-12/--space-16`、`--c-stage-start~done` |
| `frontend/student/index.html` | `<head>` 增加 Noto Serif SC 字体加载 |
| `frontend/student/src/api/auth.ts` | 导出 `TOKEN_KEY`/`setToken`/`getToken` |
| `frontend/student/src/api/request.ts` | 401 拦截改 `getToken()` 进程防护 |
| `frontend/student/src/stores/user.ts` | `login/register/logout` 走 `setToken/getToken`；register 附赠即登录 |
| `frontend/student/src/router/index.ts` | 重写为上述路由结构 + 调用 `registerGuards` |
| `frontend/student/src/views/home/LoginView.vue` | 登录成功回跳 `redirect \|\| '/start'` |
| `frontend/student/src/views/home/RegisterView.vue` | 注册成功即登录并 `push('/start')` |
| `frontend/student/src/views/home/HomeView.vue` | 整体替换为「按 name 重定向」页 |
| `frontend/student/src/layouts/DefaultLayout.vue` | 删除 |

**不动**：`src/main.ts`（全局注册图标）、`vite.config.ts`、`tsconfig*`、`src/App.vue`。

---

### Task 1: 设计 Token 与 display 字体

**Files:**
- Modify: `frontend/student/src/styles/variables.css`
- Modify: `frontend/student/index.html`

**Interfaces:**
- Consumes: 既有 `--c-brand*`、`--space-1..8`、`--radius-*`、`--shadow-*`、`--duration-*`、`--ease-*`（保留不动）。
- Produces（供 Task 6 布局与阶段 C 使用）：
  - `--font-display: 'Noto Serif SC', 'Songti SC', serif`
  - `--space-12: 48px`、`--space-16: 64px`
  - `--c-stage-start: #64748b; --c-stage-upload: #94a3b8; --c-stage-parsing: #38bdf8; --c-stage-jobs: #34d399; --c-stage-matching: #fbbf24; --c-stage-career: #a78bfa; --c-stage-report: #fb7185; --c-stage-done: #6366f1`

- [ ] **Step 1: 追加 token 块**

在 `src/styles/variables.css` 的 `--font-sans` 行下方紧接插入（既有内容一字不动）：

```css
  --font-display: 'Noto Serif SC', 'Songti SC', serif;
```

在 Spacing 区块 `--space-8: 32px;` 后插入：

```css
  --space-12: 48px;
  --space-16: 64px;
```

在 Element Plus Override 区块之前（Transition 之后、Layout 之前）插入：

```css
  /* Stage accent colors (low saturation; stepper nodes & stage labels only) */
  --c-stage-start: #64748b;
  --c-stage-upload: #94a3b8;
  --c-stage-parsing: #38bdf8;
  --c-stage-jobs: #34d399;
  --c-stage-matching: #fbbf24;
  --c-stage-career: #a78bfa;
  --c-stage-report: #fb7185;
  --c-stage-done: #6366f1;
```

- [ ] **Step 2: index.html 引入字体**

在 `frontend/student/index.html` 的 `<link rel="icon" ... />` 之后追加：

```html
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link href="https://fonts.googleapis.com/css2?family=Noto+Serif+SC:wght@500;600;700&display=swap" rel="stylesheet">
```

- [ ] **Step 3: 验证**

Run: `cd frontend/student && npx vue-tsc -b`
Expected: 通过无输出（新 token 尚未被引用属正常，`noUnusedLocals` 不扫描 CSS）。

Run: `npm run dev`
Expected: 页面正常加载；DevTools Network 出现 `fonts.googleapis.com/css2?family=Noto+Serif+SC` 请求。若本机无外网 → 采用「替补方案」（见下注）。

> **替补方案（仅当无法访问 Google Fonts）**：阶段 C 视觉验收前，人工将思源宋体 _subset_ otf 放入 `public/` 并以 `<style>@font-face{font-family:'Noto Serif SC';...}</style>` 内联；本阶段不阻塞。

- [ ] **Step 4: Commit**

```bash
git add frontend/student/src/styles/variables.css frontend/student/index.html
git commit -m "feat(student): display font & extended design tokens"
```

---

### Task 2: auth 模块 token 单一来源

**背景:** request.ts 401 拦截目前直接 `localStorage.removeItem('access_token')`。改为经 `getToken()` 比对，避免「登出清 token 后才拿到新 token」竞态下的误删。auth.ts 与 request.ts 互相 import 属安全循环：`getToken`/`authApi` 均为调用时求值，非模块初始化时执行。

**Files:**
- Modify: `frontend/student/src/api/auth.ts`
- Modify: `frontend/student/src/api/request.ts`
- Modify: `frontend/student/src/stores/user.ts`

**Interfaces:**
- Consumes: 现有 `authApi.login`（`TokenResponse`）、`authApi.register`（返回 `UserInfo`，不签发 token）。
- Produces: `TOKEN_KEY: string`（`'access_token'`）、`setToken(token: string): void`、`getToken(): string`（无值返回 `''`）→ 供 Task 3/4 守卫与 Login/Register 使用。

- [ ] **Step 1: auth.ts 追加 helper**

在 `auth.ts` 的 `export interface TokenResponse { ... }` 之后、`export const authApi = { ... }` 之前插入：

```ts
export const TOKEN_KEY = 'access_token'

export function setToken(token: string) {
  localStorage.setItem(TOKEN_KEY, token)
}

export function getToken(): string {
  return localStorage.getItem(TOKEN_KEY) || ''
}
```

- [ ] **Step 2: request.ts 401 分支进程防护**

先读 `frontend/student/src/api/request.ts`，将 401 分支（现为 `localStorage.removeItem('access_token')` + 跳转 `/login`）改为：

```ts
    if (error.response?.status === 401) {
      const existing = localStorage.getItem(TOKEN_KEY)
      if (existing && getToken() === existing) {
        localStorage.removeItem(TOKEN_KEY)
      }
      window.location.href = '/login'
    }
```

并在文件顶部 `import request from './request'` 之外追加 `import { getToken, TOKEN_KEY } from './auth'`。保留拦截器原有的「已在 /login /register 不重复跳转」判断。

- [ ] **Step 3: user.ts 收敛读写**

将 `stores/user.ts` 整体替换为：

```ts
import { defineStore } from 'pinia'
import { ref } from 'vue'
import { authApi, getToken, setToken, TOKEN_KEY, type UserInfo } from '../api/auth'

export const useUserStore = defineStore('user', () => {
  const token = ref(getToken())
  const userInfo = ref<UserInfo | null>(null)

  async function login(username: string, password: string) {
    const res = await authApi.login({ username, password })
    token.value = res.access_token
    setToken(res.access_token)
    await fetchUserInfo()
  }

  async function register(username: string, password: string, email?: string) {
    const user = await authApi.register({ username, password, email })
    // 注册接口不签发 token，需再用凭据换取；userInfo 用注册返回体兜底
    const res = await authApi.login({ username, password })
    token.value = res.access_token
    setToken(res.access_token)
    userInfo.value = user
  }

  async function fetchUserInfo() {
    try {
      userInfo.value = await authApi.getMe()
    } catch {
      userInfo.value = null
    }
  }

  function logout() {
    token.value = ''
    userInfo.value = null
    if (getToken()) localStorage.removeItem(TOKEN_KEY)
  }

  return { token, userInfo, login, register, fetchUserInfo, logout }
})
```

- [ ] **Step 4: 验证**

Run: `cd frontend/student && npx vue-tsc -b`
Expected: 通过。（行为验证放在 Task 5 守卫走查一并做。）

- [ ] **Step 5: Commit**

```bash
git add frontend/student/src/api/auth.ts frontend/student/src/api/request.ts frontend/student/src/stores/user.ts
git commit -m "feat(student): single-source token helpers for auth & 401 guard"
```

---

### Task 3: journey API 模块 + 阶段元表 + Pinia `journey` store

**Files:**
- Create: `frontend/student/src/api/journey.ts`
- Create: `frontend/student/src/constants/journey.ts`
- Create: `frontend/student/src/stores/journey.ts`

**Interfaces:**
- Consumes: 后端 `GET /journey/status`（`backend/app/api/v1/journey.py` 已实现，返回 `{stage, resume_id?, profile_id?, match_id?, path_id?, plan_id?, report_id?}`）。
- Produces（供 Task 4 守卫、Task 6 布局）：
  - `JourneyStage = 'start' | 'upload' | 'parsing' | 'jobs' | 'matching' | 'career' | 'report' | 'done'`
  - `JourneyStatusResponse`（同上，字段可选）
  - `journeyApi.getStatus(): Promise<JourneyStatusResponse>`
  - `STAGE_META: Record<JourneyStage, { label; title; route; stepperIndex: number }>`
  - `useJourneyStore()` 暴露：`stage: Ref<JourneyStage>`、`status: Ref<JourneyStatusResponse | null>`、`offline: Ref<boolean>`、`fetchStatus(): Promise<void>`、`setStage(s: JourneyStage, status?: JourneyStatusResponse): void`、`clearCache(): void`

**缓存结构（localStorage）：** `journey.v1.stage` ← `status.stage`；`journey.v1.status` ← 整个 `JourneyStatusResponse` 的 JSON；两者互为冗余，登出时一并清除（满足「前缀清除」与「离线降级」）。

- [ ] **Step 1: api/journey.ts**

```ts
/**
 * 旅程状态 API 模块
 * 封装后端旅程状态查询，作为守卫/布局定位阶段真相的来源
 * 对应后端 API: GET /api/v1/journey/status
 */

import request from './request'

export type JourneyStage =
  | 'start'
  | 'upload'
  | 'parsing'
  | 'jobs'
  | 'matching'
  | 'career'
  | 'report'
  | 'done'

export interface JourneyStatusResponse {
  stage: JourneyStage
  resume_id?: number | null
  profile_id?: number | null
  match_id?: number | null
  path_id?: number | null
  plan_id?: number | null
  report_id?: number | null
}

export const journeyApi = {
  getStatus: (): Promise<JourneyStatusResponse> =>
    request.get<any, JourneyStatusResponse>('/journey/status'),
}
```

- [ ] **Step 2: constants/journey.ts（阶段元表）**

```ts
import type { JourneyStage } from '@/api/journey'

export const STAGE_META: Record<JourneyStage, { label: string; title: string; route: string; stepperIndex: number }> = {
  start:    { label: '开始',     title: '开始',     route: '/start',     stepperIndex: 0 },
  upload:   { label: '上传简历', title: '上传简历', route: '/upload',    stepperIndex: 1 },
  parsing:  { label: '画像解析', title: '画像解析', route: '/parsing',   stepperIndex: 2 },
  jobs:     { label: '选择岗位', title: '选择岗位', route: '/jobs',      stepperIndex: 3 },
  matching: { label: '人岗匹配', title: '人岗匹配', route: '/matching',  stepperIndex: 4 },
  career:   { label: '成长路线', title: '成长路线', route: '/career',    stepperIndex: 5 },
  report:   { label: '职业报告', title: '职业报告', route: '/report',    stepperIndex: 6 },
  done:     { label: '成果总览', title: '成果总览', route: '/dashboard', stepperIndex: 7 },
}
```

- [ ] **Step 3: stores/journey.ts**

```ts
import { defineStore } from 'pinia'
import { ref } from 'vue'
import { journeyApi, type JourneyStage, type JourneyStatusResponse } from '@/api/journey'
import { STAGE_META } from '@/constants/journey'

const CACHE_PREFIX = 'journey.v1.'

function cacheKey(name: string) {
  return `${CACHE_PREFIX}${name}`
}

export const useJourneyStore = defineStore('journey', () => {
  const stage = ref<JourneyStage>('start')
  const status = ref<JourneyStatusResponse | null>(null)
  const offline = ref(false)

  function applyToCache(s: JourneyStatusResponse) {
    localStorage.setItem(cacheKey('stage'), s.stage)
    localStorage.setItem(cacheKey('status'), JSON.stringify(s))
  }

  function readFromCache(): JourneyStatusResponse | null {
    const raw = localStorage.getItem(cacheKey('status'))
    if (!raw) return null
    try {
      const parsed = JSON.parse(raw) as JourneyStatusResponse
      if (!parsed || typeof parsed.stage !== 'string') return null
      return parsed
    } catch {
      return null
    }
  }

  async function fetchStatus() {
    try {
      const res = await journeyApi.getStatus()
      status.value = res
      stage.value = res.stage
      applyToCache(res)
      offline.value = false
    } catch (err: any) {
      // 401 抛给守卫按登出处理；其余失败降级缓存
      if (err?.response?.status === 401) throw err
      const cached = readFromCache()
      if (cached) {
        status.value = cached
        stage.value = cached.stage
        offline.value = true
      }
      // 无缓存：保持默认 '/start'，静默
    }
  }

  function setStage(s: JourneyStage, s2?: JourneyStatusResponse) {
    stage.value = s
    const next = s2 ?? ({ ...(status.value ?? {}), stage: s } as JourneyStatusResponse)
    status.value = next
    applyToCache(next)
  }

  function clearCache() {
    Object.keys(localStorage)
      .filter(k => k.startsWith(CACHE_PREFIX))
      .forEach(k => localStorage.removeItem(k))
  }

  return { stage, status, offline, fetchStatus, setStage, clearCache }
})
```

> 注：`setStage` 供阶段 C 各成果页在推进前落缓存（`setStage('parsing', {...})`）；本阶段守卫亦可调用。

- [ ] **Step 4: 验证**

Run: `cd frontend/student && npx vue-tsc -b`
Expected: 通过；`vue-tsc` 不报 `localStorage`/`JSON` 类型问题（DOM lib 已含）。

- [ ] **Step 5: Commit**

```bash
git add frontend/student/src/api/journey.ts frontend/student/src/constants/journey.ts frontend/student/src/stores/journey.ts
git commit -m "feat(student): journey api, stage meta & pinia store with cache"
```

---

### Task 4: 路由骨架 + guards

**Files:**
- Create: `frontend/student/src/router/guards.ts`
- Modify: `frontend/student/src/router/index.ts`（重写）
- Modify: `frontend/student/src/views/home/HomeView.vue`（整体替换）
- Delete: `frontend/student/src/layouts/DefaultLayout.vue`

**Interfaces:**
- Consumes: `getToken`（Task 2）、`journeyApi`/`STAGE_META`（Task 3）、`useJourneyStore`（Task 3）。
- Produces: `registerGuards(router: Router): void`；`JourneyLayout.vue` 父组件承载的嵌套路由（Task 6 创建该布局组件，路由先引用占位组件则构建期报缺失——**本任务先创建 `JourneyLayout.vue` 的空壳**，Task 6 补全内容，见 Step 0）。

- [ ] **Step 0: JourneyLayout 空壳（防路由引用缺失）**

`frontend/student/src/layouts/JourneyLayout.vue`（本任务先放三行壳，Task 6 用完整实现覆盖）：

```vue
<template>
  <div class="journey-layout">
    <router-view />
  </div>
</template>
```

- [ ] **Step 1: 重写 router/index.ts**

```ts
import { createRouter, createWebHistory } from 'vue-router'
import type { RouteRecordRaw } from 'vue-router'
import JourneyLayout from '../layouts/JourneyLayout.vue'
import { registerGuards } from './guards'

const routes: RouteRecordRaw[] = [
  {
    path: '/login',
    name: 'Login',
    component: () => import('../views/home/LoginView.vue'),
    meta: { guestOnly: true, title: '登录' },
  },
  {
    path: '/register',
    name: 'Register',
    component: () => import('../views/home/RegisterView.vue'),
    meta: { guestOnly: true, title: '注册' },
  },
  {
    // 公共开场页：未登录可访问；已登录由守卫重定向到当前阶段
    path: '/start',
    name: 'Start',
    component: () => import('../views/journey/StartView.vue'),
    meta: { requiresAuth: false, title: '开始' },
  },
  {
    // 旅程父布局：7 个阶段页 + /chat 作为绝对路径子路由挂载
    path: '/',
    name: 'JourneyRoot',
    component: JourneyLayout,
    meta: { requiresAuth: true },
    children: [
      {
        path: '/upload',
        name: 'Upload',
        component: () => import('../views/journey/UploadView.vue'),
        meta: { stage: 'upload', title: '上传简历' },
      },
      {
        path: '/parsing',
        name: 'Parsing',
        component: () => import('../views/journey/ParsingView.vue'),
        meta: { stage: 'parsing', title: '画像解析' },
      },
      {
        path: '/jobs',
        name: 'Jobs',
        component: () => import('../views/journey/JobsView.vue'),
        meta: { stage: 'jobs', title: '选择岗位' },
      },
      {
        path: '/matching',
        name: 'Matching',
        component: () => import('../views/journey/MatchingView.vue'),
        meta: { stage: 'matching', title: '人岗匹配' },
      },
      {
        path: '/career',
        name: 'Career',
        component: () => import('../views/journey/CareerView.vue'),
        meta: { stage: 'career', title: '成长路线' },
      },
      {
        path: '/report',
        name: 'Report',
        component: () => import('../views/journey/ReportView.vue'),
        meta: { stage: 'report', title: '职业报告' },
      },
      {
        path: '/dashboard',
        name: 'Dashboard',
        component: () => import('../views/journey/DashboardView.vue'),
        meta: { stage: 'done', title: '成果总览' },
      },
      {
        path: '/chat',
        name: 'Chat',
        component: () => import('../views/chat/ChatView.vue'),
        meta: { title: 'AI 对话' },
      },
      // 根路径 → /start，由守卫接续处理
      { path: '', redirect: '/start' },
    ],
  },
  // 404 → /start，由守卫按登录态归位
  {
    path: '/:pathMatch(.*)*',
    name: 'NotFound',
    redirect: '/start',
  },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior(_to, _from, savedPosition) {
    if (savedPosition) return savedPosition
    return { top: 0 }
  },
})

registerGuards(router)

export default router
```

> 注意：子路由 `path` 以 `/` 开头即为绝对路径，vue-router 4 据此让父组件仍作为外壳渲染，URL 不受影响。

- [ ] **Step 2: 写 guards.ts**

```ts
import type { Router } from 'vue-router'
import { ElMessage } from 'element-plus'
import { getToken } from '../api/auth'
import { STAGE_META } from '../constants/journey'
import { useJourneyStore } from '../stores/journey'

export function registerGuards(router: Router) {
  router.beforeEach(async (to, _from, next) => {
    const token = getToken()

    // 页面标题（沿用既有约定）
    const title = to.meta.title as string | undefined
    document.title = title ? `${title} - CareerAgent` : 'CareerAgent - 大学生职业规划智能体'

    const requiresAuth = to.matched.some(r => r.meta.requiresAuth === true)
    const guestOnly = to.matched.some(r => r.meta.guestOnly === true)

    // 1) 需登录但未登录 → 登录页并带回跳
    if (requiresAuth && !token) {
      ElMessage.warning('请先登录')
      next({ path: '/login', query: { redirect: to.fullPath } })
      return
    }

    // 2) 已登录访问 /login /register /start（招待归位）：按后端 stage 定位
    if (token && (guestOnly || to.path === '/start')) {
      await redirectToStage(next, token)
      return
    }

    next()
  })
}

async function redirectToStage(
  next: (arg?: unknown) => void,
  _token: string,
) {
  try {
    const store = useJourneyStore()
    await store.fetchStatus()
    const route = STAGE_META[store.stage]?.route ?? '/start'
    next({ path: route })
  } catch (err: any) {
    if (err?.response?.status === 401) {
      // token 失效：清空 token 与本地缓存，回登录页
      const store = useJourneyStore()
      store.clearCache()
      localStorage.removeItem('access_token')
      next({ path: '/login' })
      return
    }
    next({ path: '/start' })
  }
}
```

- [ ] **Step 3: HomeView 替换为重定向页**

将 `frontend/student/src/views/home/HomeView.vue` **整个文件**替换为：

```vue
<script setup lang="ts">
import { useRoute } from 'vue-router'

const name = useRoute().name
if (name === 'Home') window.location.replace('/dashboard')
if (name === 'Chat') window.location.replace('/chat')
</script>

<template>
  <div style="min-height:100vh;display:flex;align-items:center;justify-content:center;color:var(--c-text-3)">
    跳转中…
  </div>
</template>
```

- [ ] **Step 4: 删除 DefaultLayout**

```bash
git rm frontend/student/src/layouts/DefaultLayout.vue
```

- [ ] **Step 5: 验证**

Run: `cd frontend/student && npx vue-tsc -b`
Expected: 通过（此时阶段占位页 `views/journey/*.vue` 尚不存在 → **Step 1 构建会失败**；先执行 Task 6 Step 3 前的「占位页最小文件」——即在 Execute Step 1 之前，先为 8 个 `views/journey/*.vue` 各建最小 `template` 空壳，或用 `git mv` 保留。**推荐顺序：本任务先只建 `guards.ts` 与路由文件并注释 404 路由，待 Task 6 产出全部占位页后再取消注释**；若按真实顺序执行，直接先做 Task 6 Step 3 的占位页再回头验证本任务。）

> 执行提示：为消除循环依赖，推荐按「Task 4 Step 0 + Step 2（guards）先落地，占位页交付于 Task 6」的路径推进；路由文件 404 段在最末验证前保持可编译状态（未知路径守卫推断即可）。实际执行时以「每步后 `vue-tsc -b` 通过」为准，允许 Task 4/Task 6 交错。

- [ ] **Step 6: Commit**

```bash
git add frontend/student/src/router frontend/student/src/views/home/HomeView.vue
git commit -m "feat(student): journey route skeleton & stage-aware guards"
```

---

### Task 5: Login/Register 重定向优化

**Files:**
- Modify: `frontend/student/src/views/home/LoginView.vue`
- Modify: `frontend/student/src/views/home/RegisterView.vue`

**Interfaces:**
- Consumes: `userStore.login/register`（Task 2 已改）、`router`.
- Produces: 登录成功 → `redirect` query 或 `/start`；注册成功 → 自动登录 → `/start`。

- [ ] **Step 1: LoginView 回跳**

`handleLogin` 中将 `router.push('/')` 改为：

```ts
    await userStore.login(form.value.username, form.value.password)
    ElMessage.success('登录成功')
    const redirect = (router.currentRoute.value.query.redirect as string) || '/start'
    router.push(redirect)
```

其余（shake/loading）不动。

- [ ] **Step 2: RegisterView 注册即入旅程**

`handleRegister` 中将：

```ts
    await userStore.register(form.value.username, form.value.password, form.value.email || undefined)
    ElMessage.success('注册成功，请登录')
    router.push('/login')
```

改为：

```ts
    await userStore.register(form.value.username, form.value.password, form.value.email || undefined)
    ElMessage.success('注册成功，开始你的成长旅程')
    router.push('/start')
```

（`userStore.register` 内部已完成自动登录；模板无「注册成功，请登录」字样，无需改模板。）

- [ ] **Step 3: 验证（守卫生效走查）**

Run: `npm run dev`（后端 8001 已运行）
- 未登录访问 `/upload` → 跳 `/login?redirect=/upload`，登录后回 `/upload`。
- 新用户登录 → 落 `/start`；老用户（有简历等数据）→ 落后端 stage 对应页。
- 已登录访问 `/login` / `/register` / `/start` → 归位当前阶段页。
- 已登录访问 `/nonexistent` → 经 404 重定向 `/start` → 守卫归位阶段页。
- Console 无报错；`STAGE_META` 无缺键。

- [ ] **Step 4: Commit**

```bash
git add frontend/student/src/views/home/LoginView.vue frontend/student/src/views/home/RegisterView.vue
git commit -m "feat(student): auth-flow redirects into journey stage"
```

---

### Task 6: JourneyLayout + Stepper + 阶段占位页

**Files:**
- Create: `frontend/student/src/layouts/JourneyLayout.vue`（覆盖 Task 4 空壳）
- Create: `frontend/student/src/components/JourneyStepper.vue`
- Create: `frontend/student/src/components/JourneyStageShell.vue`
- Create: `frontend/student/src/views/journey/StartView.vue`
- Create: `frontend/student/src/views/journey/UploadView.vue`
- Create: `frontend/student/src/views/journey/ParsingView.vue`
- Create: `frontend/student/src/views/journey/JobsView.vue`
- Create: `frontend/student/src/views/journey/MatchingView.vue`
- Create: `frontend/student/src/views/journey/CareerView.vue`
- Create: `frontend/student/src/views/journey/ReportView.vue`
- Create: `frontend/student/src/views/journey/DashboardView.vue`

**Interfaces:**
- Consumes: `useJourneyStore`（`stage`/`offline`）、`STAGE_META`、`useUserStore`、vue-router（`useRoute/useRouter`）。
- Produces: 顶栏「我在 X」+「下一步：Y」、Stepper 7 节点（✓/●/🔒）、≤720px 内容区、底部「下一步」门控按钮。阶段 C 页面替换占位页并复用本布局/壳。

- [ ] **Step 1: JourneyStepper.vue**

```vue
<script setup lang="ts">
export interface StepperItem {
  label: string
  state: 'done' | 'current' | 'locked'
}

defineProps<{ items: StepperItem[] }>()
</script>

<template>
  <nav class="journey-stepper">
    <div
      v-for="item in items"
      :key="item.label"
      class="step"
      :class="`step-${item.state}`"
    >
      <span class="step-dot">
        <span v-if="item.state === 'done'" class="step-check">✓</span>
        <span v-else-if="item.state === 'current'" class="step-breathe"></span>
      </span>
      <span class="step-label">{{ item.label }}</span>
    </div>
  </nav>
</template>

<style scoped>
.journey-stepper {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: var(--space-4);
  padding: var(--space-5) var(--space-6);
  border-bottom: 1px solid var(--c-bg-mute);
  background: var(--c-surface);
}
.step {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: var(--c-text-3);
}
.step-dot {
  width: 16px;
  height: 16px;
  border-radius: var(--radius-full);
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 10px;
  font-weight: 700;
}
.step-done .step-dot {
  background: var(--c-stage-done);
  color: #fff;
}
.step-done .step-label {
  color: var(--c-text-2);
}
.step-current .step-dot {
  background: transparent;
  border: 2px solid var(--c-stage-done);
}
.step-current .step-label {
  color: var(--c-text-1);
  font-weight: 600;
}
.step-locked .step-dot {
  border: 1px solid var(--c-bg-mute);
}
.step-breathe {
  width: 6px;
  height: 6px;
  border-radius: var(--radius-full);
  background: var(--c-stage-done);
  animation: breathe 1.8s ease-in-out infinite;
}
.step-check {
  line-height: 1;
}
@keyframes breathe {
  0%, 100% { transform: scale(1); opacity: 1; }
  50% { transform: scale(1.4); opacity: 0.4; }
}
</style>
```

> 本组件只含「呼吸」这一处微动效（`@keyframes breathe`），是 spec §4.3 允许的「当前节点 ● 呼吸」；全部颜色来自 Token，无硬编码。

- [ ] **Step 2: JourneyStageShell.vue（占位壳）**

```vue
<script setup lang="ts">
defineProps<{ title: string; description: string }>()
</script>

<template>
  <section class="journey-shell">
    <h2 class="journey-shell-title">{{ title }}</h2>
    <p class="journey-shell-desc">{{ description }}</p>
    <div class="journey-shell-empty">
      <p>该阶段将在后续迭代中实现</p>
    </div>
  </section>
</template>

<style scoped>
.journey-shell {
  max-width: 720px;
  margin: 0 auto;
  text-align: center;
}
.journey-shell-title {
  font-family: var(--font-display);
  font-size: 28px;
  font-weight: 600;
  color: var(--c-text-1);
  margin-bottom: var(--space-3);
}
.journey-shell-desc {
  font-size: 15px;
  color: var(--c-text-2);
  margin-bottom: var(--space-8);
}
.journey-shell-empty {
  background: var(--c-surface);
  border: 1px solid var(--c-bg-mute);
  border-radius: var(--radius-md);
  padding: var(--space-8);
  color: var(--c-text-3);
}
</style>
```

- [ ] **Step 3: 7 个占位页（同构，仅文案不同）**

`UploadView.vue`：

```vue
<script setup lang="ts">
import JourneyStageShell from '@/components/JourneyStageShell.vue'
</script>

<template>
  <JourneyStageShell title="上传简历" description="上传 PDF 简历，填写基本信息，开始你的成长旅程。" />
</template>
```

其余 6 个除 `title`/`description` 外逐字相同：

- `ParsingView.vue`：`title="画像解析"` `description="等待五层能力解析完成，查看你的能力画像。"`
- `JobsView.vue`：`title="选择岗位"` `description="浏览公开岗位，选择 1 个意向岗位。"`
- `MatchingView.vue`：`title="人岗匹配"` `description="点击匹配，等待星点聚拢，查看人岗匹配结果。"`
- `CareerView.vue`：`title="成长路线"` `description="生成你的职业路线与成长计划。"`
- `ReportView.vue`：`title="职业报告"` `description="生成你的职业规划报告，可下载全文。"`
- `DashboardView.vue`：`title="成果总览"` `description="回望你全部旅程成果。"`

`StartView.vue`（开场页，`--font-display` hero + 单一 CTA）：

```vue
<script setup lang="ts">
import { useRouter } from 'vue-router'
import { useUserStore } from '@/stores/user'

const router = useRouter()
const userStore = useUserStore()

function enter() {
  if (userStore.token) router.push('/upload')
  else router.push({ path: '/login', query: { redirect: '/upload' } })
}
</script>

<template>
  <section class="start-view">
    <h1 class="start-title">大学生职业规划智能体</h1>
    <p class="start-sub">上传你的简历，从自我认知开始，走完从画像到报告的完整成长旅程。</p>
    <button class="start-cta hover-lift press-effect" @click="enter">开始我的成长旅程</button>
  </section>
</template>

<style scoped>
.start-view {
  min-height: 100vh;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  gap: var(--space-6);
  padding: var(--space-8);
  background: var(--c-bg);
}
.start-title {
  font-family: var(--font-display);
  font-size: 40px;
  font-weight: 700;
  color: var(--c-text-1);
}
.start-sub {
  font-size: 17px;
  color: var(--c-text-2);
  max-width: 480px;
  line-height: 1.7;
}
.start-cta {
  padding: 14px 40px;
  border-radius: var(--radius-full);
  background: var(--c-brand-gradient);
  color: #fff;
  font-size: 16px;
  font-weight: 600;
  border: none;
  cursor: pointer;
  margin-top: var(--space-6);
}
</style>
```

- [ ] **Step 4: JourneyLayout.vue（覆盖空壳）**

```vue
<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { STAGE_META } from '@/constants/journey'
import type { JourneyStage } from '@/api/journey'
import { useJourneyStore } from '@/stores/journey'
import { useUserStore } from '@/stores/user'
import JourneyStepper from '@/components/JourneyStepper.vue'

const route = useRoute()
const router = useRouter()
const journey = useJourneyStore()
const userStore = useUserStore()

const STAGE_KEYS: JourneyStage[] = ['upload', 'parsing', 'jobs', 'matching', 'career', 'report', 'done']

const currentStageKey = computed<JourneyStage>(() => {
  const s = route.meta.stage as JourneyStage | undefined
  return s ?? 'upload'
})
const currentIndex = computed(() => STAGE_META[currentStageKey.value].stepperIndex)

const stepperItems = computed(() =>
  STAGE_KEYS.map(key => ({
    label: STAGE_META[key].label,
    state: (STAGE_META[key].stepperIndex < currentIndex.value
      ? 'done'
      : STAGE_META[key].stepperIndex === currentIndex.value
        ? 'current'
        : 'locked') as 'done' | 'current' | 'locked',
  })),
)

const headerText = computed(() => {
  const s = route.meta.stage as JourneyStage | undefined
  if (!s) return 'AI 对话'          // /chat 等非阶段页
  return `我在 ${STAGE_META[s].title}`
})

const nextStageText = computed(() => {
  const s = route.meta.stage as JourneyStage | undefined
  if (!s) return ''
  const idx = STAGE_META[s].stepperIndex
  if (idx >= 7) return '旅程已完成'
  return `下一步：${STAGE_META[STAGE_KEYS[idx]].label}`
})

function canAdvance() {
  return false // 阶段 B 占位：无产出校验，始终禁用；阶段 C 逐步开闸
}

function handleAdvance() {
  if (!canAdvance()) return
}
</script>

<template>
  <div class="journey-layout">
    <header class="journey-bar">
      <router-link to="/dashboard" class="brand">CareerAgent</router-link>
      <div class="stage-pocket">
        <span class="stage-here">{{ headerText }}</span>
        <span v-if="nextStageText" class="stage-next">{{ nextStageText }}</span>
      </div>
      <div class="user-area">
        <router-link to="/chat" class="chat-link">AI 对话</router-link>
        <el-dropdown trigger="click">
          <span class="user-pill">{{ userStore.userInfo?.username || '我' }}</span>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item @click="userStore.logout()">退出登录</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>
    </header>

    <JourneyStepper :items="stepperItems" />

    <main class="journey-content">
      <router-view v-slot="{ Component, route: childRoute }">
        <Transition name="page-slide" mode="out-in">
          <component :is="Component" :key="childRoute.path" />
        </Transition>
      </router-view>
      <p v-if="journey.offline" class="offline-hint">离线缓存</p>
    </main>

    <nav class="journey-actions">
      <el-button
        type="primary"
        :disabled="!canAdvance()"
        class="advance-btn"
        @click="handleAdvance"
      >
        下一步
      </el-button>
    </nav>
  </div>
</template>

<style scoped>
.journey-layout {
  min-height: 100vh;
  display: flex;
  flex-direction: column;
  background: var(--c-bg);
}
.journey-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-4);
  padding: var(--space-4) var(--space-8);
  border-bottom: 1px solid var(--c-bg-mute);
  background: var(--c-surface);
}
.brand {
  font-family: var(--font-display);
  font-size: 18px;
  font-weight: 600;
  color: var(--c-text-1);
  text-decoration: none;
  white-space: nowrap;
}
.stage-pocket {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
}
.stage-here {
  font-size: 14px;
  font-weight: 600;
  color: var(--c-text-1);
}
.stage-next {
  font-size: 12px;
  color: var(--c-text-3);
}
.user-area {
  display: flex;
  align-items: center;
  gap: var(--space-4);
}
.chat-link {
  font-size: 13px;
  color: var(--c-brand);
  text-decoration: none;
}
.user-pill {
  cursor: pointer;
  font-size: 13px;
  color: var(--c-text-1);
}
.journey-content {
  flex: 1;
  width: 100%;
  max-width: 720px;
  margin: 0 auto;
  padding: var(--space-12) var(--space-6) var(--space-8);
}
.offline-hint {
  text-align: center;
  font-size: 12px;
  color: var(--c-warning);
  margin-top: var(--space-4);
}
.journey-actions {
  padding: var(--space-5) var(--space-8);
  display: flex;
  justify-content: center;
  border-top: 1px solid var(--c-bg-mute);
  background: var(--c-surface);
}
.advance-btn {
  min-width: 200px;
  height: 44px;
}
</style>
```

> 阶段切换过渡：`<Transition>` 使用既有 `page-slide`（`--duration-normal` + `--ease-out`）——spec §4.2 要求的「150–200ms 淡入 + 8px 上移」由既有 `.page-slide-*`（opacity + translateY(12px→0)）承担，速度为 `--duration-normal`（250ms），如需收紧到 `--duration-fast`（150ms）只改 `transitions.css` 一条规则（**可选，联动 spec 字面值**，见 Self-Review）。

- [ ] **Step 5: 验证**

Run: `cd frontend/student && npx vue-tsc -b`
Expected: 全项目类型检查通过（含此前所有任务产物）。

Run: `npm run build`
Expected: `vue-tsc -b && vite build` 均通过，dist 含各占位 chunk。

浏览器走查（后端 8001 运行）：
- `/start` 未登录可见；点 CTA → `/login?redirect=/upload`。
- 登录新账号 → 落 `/upload`；Stepper：upload=●、后续 6 节点=🔒。
- `/dashboard` 顶栏「我在 成果总览 / 旅程已完成」，Stepper 全 ✓（线性规则：idx < 7 全为 done）。
- `.journey-content` 宽 720px；页面无横向滚动条。
- 「下一步」按钮禁用（门控关闭）。

- [ ] **Step 6: Commit**

```bash
git add frontend/student/src/layouts/JourneyLayout.vue frontend/student/src/components/JourneyStepper.vue frontend/student/src/components/JourneyStageShell.vue frontend/student/src/views/journey
git commit -m "feat(student): journey layout, stepper & stage placeholder pages"
```

---

### Task 7: 收尾全量验证

**Files:**
- （无新增；仅验证与修补既有文件）

**Interfaces:**
- Consumes: Task 1–6 全部产物。

- [ ] **Step 1: 类型检查 + 构建**

Run: `cd frontend/student && npx vue-tsc -b && npm run build`
Expected: 双命令通过，无告警。

- [ ] **Step 2: 浏览器旅程走查**

业务基础（`npm run dev`，后端 8001）：
1. 未登录 `/upload` → `/login?redirect=/upload` → 登录 → 回 `/upload`。
2. 已登录访问 `/login`、`/register`、`/start`、`/nonexistent` → 均归位后端 stage 页。
3. Stepper：当前=●呼吸、之前=✓、之后=🔒；顶栏「我在 X / 下一步：Y」。
4. 刷新任意阶段页：位置保持、Console 无报错。
5. DevTools → Application → Local Storage：`journey.v1.stage` 与 `journey.v1.status` 存在。
6. 退出登录：`journey.v1.*` 消失，无残留。

- [ ] **Step 3: （冒烟）后端停服降级**

停后端容器 → 刷新已缓存的 `/upload` → 页面仍渲染（缓存兜底），出现「离线缓存」黄色提示。恢复后端。

- [ ] **Step 4: （冒烟）token 失效清场**

后端（人工）使 token 失效 → 触 401 → 拦截器经 `getToken()` 比对后清除 token 并跳 `/login`；无孤儿 token。

- [ ] **Step 5: Commit**

```bash
git add frontend/student/src
git commit -m "chore(student): phase B verification fixes"
```

---

## Self-Review

**1. Spec coverage**

| Spec 要求 | 落点 |
|---|---|
| §4.1 `--font-display`（Noto Serif SC，仅 hero/阶段标题） | Task 1（Token+字体加载）；Task 6（`.start-title`、`.journey-shell-title`、`.brand` 用之，仅此三处） |
| §4.1 `--space-12: 48px`、`--space-16: 64px` | Task 1 定义；Task 6 `.journey-content` 用 `--space-12`；`--space-16` 于 Stage C hero 留白使用（占位期预留给 C） |
| §4.1 阶段低饱和辅助色（仅 stepper 节点与阶段标签） | Task 1（`--c-stage-*`）；Task 6 Step 1 用于 Stepper dot/标签 |
| §4.1 克制原则（≤2 动效、≤3 档阴影、全 token） | 全站动效仅「breathe」（现有 `animate-fade-in-up`/`page-slide` 为既有）；无新增阴影档位 |
| §3.3 `GET /journey/status` = 唯一阶段真相 | Task 3 `fetchStatus` + Task 4 守卫 `redirectToStage` |
| §3.3 缓存 `journey.v1.` 前缀、登出清除、离线降级 | Task 3 `CACHE_PREFIX`/`clearCache`/降级；Task 7 Step 2.6/3 冒烟验证 |
| §3.2 路由清单（8 页 + /chat；删 /resume /profile） | Task 4 路由表（无 /resume /profile）|
| §3.2 beforeEach 三分支 | Task 4 Step 2 guards（未登录/login、guestOnly、未知路径 404→/start→stage 归位）|
| §4.2 JourneyLayout（顶栏 我在X/下一步Y + Stepper ✓/●/🔒 + ≤720 居中 + 底部推进门控） | Task 6 Step 4 |
| §4.2 切换过渡（150–200ms 淡入 + 8px 上移） | Task 6 `page-slide`；速度 `--duration-normal` 250ms → 见下方说明 |
| §8 阶段 B 范围 = 设计底座 | Task 1–7 |

**过渡速度说明**：spec §4.2 字面「150–200ms」，既有 `.page-slide` 用 `--duration-normal`（250ms）。为忠实 spec 且不新增类名，执行时可将 `transitions.css` 的 `.page-slide-*` 三条 transition 改为 `var(--duration-fast)`（150ms）——**单文件两行改动**，属 Task 6 的可选内联步骤；若保留 250ms 亦不违反「克制」精神，但建议按 spec 字面收紧。

**2. Placeholder scan**

- 无 TBD/TODO/「handle edge cases」；代码步骤均含实际代码。
- `JourneyLayout` 空壳（Task 4 Step 0）在后述 Task 6 Step 4 被完整覆盖，非永久占位。
- 计划内唯一的宽松项是 Task 4/6 交错提示（执行顺序说明），非占位。

**3. Type consistency**

- `JourneyStage`：Task 3 定义，Task 4 路由 `meta.stage`、Task 6 `currentStageKey`/`STAGE_KEYS` 全部使用同一联合。
- `STAGE_META[stage].stepperIndex: number`：Task 3 定义；Task 6 `currentIndex`/`stepperItems`/`nextStageText` 一致引用。
- `registerGuards(router: Router)`：Task 4 定义并导入，Task 4 Step 1 调用，签名一致。
- Pinia store：`fetchStatus()` 在守卫中 `await`，401 时 `throw err` 且守卫捕获分支一致（`store.clearCache()` + `localStorage.removeItem('access_token')`）；注意守卫内直用 `localStorage.removeItem('access_token')` 须与 Task 2 的 `TOKEN_KEY` 常量一致（值为 `'access_token'`，为防 import 循环，守卫文本常量与常量相等）——执行时建议改为 `import { TOKEN_KEY } from '../api/auth'`（无环，getToken 已在守卫使用）。
- `StepperItem`：Task 6 Step 1 导出并作为 props；Step 4 `stepperItems` 计算 state 联合匹配。
- 缓存 key：`journey.v1.` 前缀在 store 内唯一定义；Task 7 冒烟检查 localStorage 键与其一致。
- HomeView 重定向：`useRoute().name`（`'Home' | 'Chat'`）与路由 name 匹配；`window.location.replace` 非 router 跳转——已登录跳 /dashboard（重定向目标在 Phase C 交付，阶段 B 落此中转页合理：路由已挂 /dashboard，未命中任何业务代码）。

**已知开放项（不阻塞阶段 B）**：Stepper「完成节点 ✓ 柔光圈扩散」「匹配星点聚拢」为阶段 C 微交互（§4.3），本阶段仅保留「当前节点呼吸」；`--space-16` 留待阶段 C hero 使用；`/chat` 暂在 JourneyLayout 内渲染（阶段 C 可将 chat 收为独立顶层页，见 spec §3.2「从总览/顶栏进入」）。

---

## Execution Handoff

Plan complete and saved to `docs/superpowers/plans/2026-09-12-student-frontend-phase-b.md`. Two execution options:

**1. Subagent-Driven (recommended)** - I dispatch a fresh subagent per task, review between tasks, fast iteration

**2. Inline Execution** - Execute tasks in this session using executing-plans, batch execution with checkpoints

Which approach?