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
  base: '/',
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
    port: 5173,
    proxy: {
      '/api': {
        // 后端以 Docker 运行：容器内 8001，宿主机映射 8002（见 docs/本地运行启动说明.md）
        // 若改用本地原生 uvicorn（--port 8001），改回 http://localhost:8001
        target: 'http://localhost:8002',
        changeOrigin: true,
        // 简历解析最长等 330s、报告生成 180s：代理超时不能短于这些长请求，否则浏览器先吃 504。
        timeout: 330000,
        proxyTimeout: 330000,
      },
    },
  },
})
