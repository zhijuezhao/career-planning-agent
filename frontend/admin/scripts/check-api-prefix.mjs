/**
 * 前端 API 前缀自检：所有 admin 接口必须是 `/v1/admin/...`。
 *
 * 为什么需要它：request.ts 的 baseURL 是 `/api`，后端路由都在 `/api/v1` 下。
 * 写成 `/admin/xxx` 会得到 404，而且只在浏览器里表现为一句 "Not Found" 弹窗，
 * 构建、类型检查都不会报错（2026-12-10 就踩过：任务中心/自动化/行业三个页面全 404）。
 */
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = fileURLToPath(new URL('../src', import.meta.url))

function walk(dir) {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    return statSync(full).isDirectory() ? walk(full) : [full]
  })
}

const offenders = []
for (const file of walk(ROOT)) {
  if (!/\.(ts|vue)$/.test(file)) continue
  const text = readFileSync(file, 'utf8')
  for (const [index, line] of text.split('\n').entries()) {
    // `includes('/admin/auth/login')` 这类前缀判断是有意的子串匹配，不算接口地址
    if (line.includes('includes(')) continue
    // 只要出现 /admin/，前面必须紧跟 /v1
    const bad = line.match(/(?<!\/v1)\/admin\//)
    if (bad) offenders.push(`${relative(ROOT, file)}:${index + 1}  ${line.trim()}`)
  }
}

if (offenders.length) {
  console.error('✗ 发现缺少 /v1 前缀的管理端接口调用（会 404）：')
  for (const item of offenders) console.error('  ' + item)
  process.exit(1)
}
console.log('✓ API 前缀检查通过：所有 /admin/ 调用都带 /v1')
