import vue from '@vitejs/plugin-vue'
import Components from 'unplugin-vue-components/vite'
import { ElementPlusResolver } from 'unplugin-vue-components/resolvers'
import { defineConfig } from 'vite'
import path from 'node:path'

export default defineConfig({
  plugins: [
    vue(),
    Components({
      // 不生成 components.d.ts：表格 slot 的强类型会暴露存量页面的 DefaultRow 类型债，
      // 先保持原有 vue-tsc 校验口径，后续单独清理类型时再开启。
      dts: false,
      dirs: [],
      // 样式已在 main.ts 全量引入，这里只负责组件按需 JS 与类型声明
      resolvers: [ElementPlusResolver({ importStyle: false })],
    }),
  ],
  base: '/admin/',
  resolve: {
    alias: {
      '@': path.resolve(__dirname, 'src'),
    },
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
  },
  server: {
    port: 5174,
    proxy: {
      // 后端以 Docker 运行：容器内 8001，宿主机映射 8002（见 docs/本地运行启动说明.md）
      // 若改用本地原生 uvicorn（--port 8001），临时改回 http://localhost:8001（改完不要提交）
      '/api': {
        target: 'http://localhost:8002',
        changeOrigin: true,
        // 审批入库这类慢接口要跑 1 分钟以上：dev server 的代理别先超时
        // （否则浏览器拿到的是 504，看起来像"后端挂了"）。
        timeout: 190000,
        proxyTimeout: 190000,
      },
    },
  },
})
