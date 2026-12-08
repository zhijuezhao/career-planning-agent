import { createApp } from 'vue'
import ElementPlus from 'element-plus'
// 顺序很重要：EP 官方样式先落地，业务令牌与全局样式后落地才能覆盖它的 :root 变量
import 'element-plus/dist/index.css'
import '@/styles/tokens.css'
import '@/styles/variables.css'
import '@/styles/transitions.css'
import '@/styles/global.css'
import * as ElementPlusIconsVue from '@element-plus/icons-vue'
import { createPinia } from 'pinia'
import router from './router'
import App from './App.vue'

const app = createApp(App)

for (const [key, component] of Object.entries(ElementPlusIconsVue)) {
  app.component(key, component)
}

app.use(createPinia())
app.use(router)
app.use(ElementPlus)
app.mount('#app')
