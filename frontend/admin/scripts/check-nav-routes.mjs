/**
 * 菜单 ↔ 路由自检：左侧导航里出现的每一个地址，路由器必须有对应页面（或其重定向）。
 *
 * 为什么需要：菜单是手写的，路由也是手写的；两处改名不同步就会出现"点进去白屏/跳仪表盘"，
 * 构建和类型检查都看不出来。合并菜单（2026-12-10）时更需要这条线兜底。
 */
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const SRC = fileURLToPath(new URL('../src', import.meta.url))
const layout = readFileSync(join(SRC, 'layouts/AdminLayout.vue'), 'utf8')
const router = readFileSync(join(SRC, 'router/index.ts'), 'utf8')

// 菜单项：{ path: '/agent', title: ... }
const menuPaths = [...layout.matchAll(/\{\s*path:\s*'(\/[^']*)'/g)].map((m) => m[1])
// 路由：children 里的 path（相对）→ 绝对路径
const routePaths = new Set(
  [...router.matchAll(/path:\s*'([^']*)'/g)]
    .map((m) => m[1])
    .filter((p) => p !== '/')
    .map((p) => (p.startsWith('/') ? p : `/${p}`)),
)
// 重定向目标也算被覆盖（旧地址仍可用）
const redirects = [...router.matchAll(/redirect:\s*\{\s*path:\s*'([^']+)'/g)].map((m) => m[1])
for (const target of redirects) routePaths.add(target)

const missing = menuPaths.filter((path) => !routePaths.has(path))

if (!menuPaths.length) {
  console.error('✗ 没有从 AdminLayout.vue 解析到任何菜单项，检查解析规则是否过期')
  process.exit(1)
}
if (missing.length) {
  console.error('✗ 菜单指向了不存在的路由：')
  for (const path of missing) console.error('  ' + path)
  process.exit(1)
}
console.log(`✓ 菜单路由检查通过：${menuPaths.length} 个菜单项都有对应页面`)
