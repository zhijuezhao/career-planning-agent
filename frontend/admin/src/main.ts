import { createApp } from 'vue'
import { createPinia } from 'pinia'
import ElementPlus, { ElMessage } from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import 'element-plus/dist/index.css'
import './styles/theme.css'
import * as ElementPlusIconsVue from '@element-plus/icons-vue'

import App from './App.vue'
import router from './router'

const app = createApp(App)

for (const [key, component] of Object.entries(ElementPlusIconsVue)) {
  app.component(key, component)
}

/**
 * 兜底：页面里 `await load()` 一旦遇到后端没起来 / 502，会变成"未捕获的 Promise 异常"，
 * 控制台一片红、界面还停在半截状态。这里统一收口成一句可读提示（3 秒内合并），
 * 原始错误仍打在控制台方便排查。业务代码该 catch 的还是要 catch。
 */
let lastNoticeAt = 0
function reportUnhandled(err: unknown) {
  const status = (err as { response?: { status?: number } })?.response?.status
  console.warn('[admin] 未捕获异常', err)
  const now = Date.now()
  if (now - lastNoticeAt < 3000) return
  lastNoticeAt = now
  ElMessage.warning(
    status ? `接口返回 ${status}，稍后重试` : '连不上后端（接口无响应），请确认服务已启动',
  )
}
app.config.errorHandler = (err) => reportUnhandled(err)
window.addEventListener('unhandledrejection', (event) => reportUnhandled(event.reason))

app.use(createPinia())
app.use(router)
// 中文语言包：分页「Total 1」、日期面板、空状态等默认英文，统一成中文
app.use(ElementPlus, { locale: zhCn })

app.mount('#app')
