import { createApp } from 'vue'
// 模板里的 el-* 组件由 unplugin-vue-components 按需引入；
// 样式仍统一走官方全量样式，顺序很重要：EP 官方样式先落地，业务令牌与全局样式后落地才能覆盖它的 :root 变量
import 'element-plus/dist/index.css'
import '@/styles/tokens.css'
import '@/styles/variables.css'
import '@/styles/transitions.css'
import '@/styles/global.css'
import { globalIcons } from './icons'
import { createPinia } from 'pinia'
import router from './router'
import App from './App.vue'

const app = createApp(App)

for (const [key, component] of Object.entries(globalIcons)) {
  app.component(key, component)
}

app.use(createPinia())
app.use(router)
app.mount('#app')
