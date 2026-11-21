import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'

function productionSources(root: string): string[] {
  return readdirSync(root).flatMap((entry) => {
    const path = join(root, entry)
    if (statSync(path).isDirectory()) return productionSources(path)
    return /\.(ts|tsx)$/.test(entry) && !/\.test\./.test(entry) ? [path] : []
  })
}

test('runtime has no Admin/product namespace, cross-app import or secret persistence sink', () => {
  const root = join(process.cwd(), 'src')
  const sources = productionSources(root)
    .map((path) => `${relative(root, path)}\n${readFileSync(path, 'utf8')}`)
    .join('\n')
  expect(sources).not.toMatch(/\/api\/admin|modules\/(Admins|Clients)|frontend\/src|Web_kassa/)
  expect(sources).not.toMatch(/cashdesk|settlement|merchant|dashboard/i)
  expect(sources).not.toMatch(/localStorage\.(setItem|getItem)\([^\n]*(password|token|csrf|session|otpauth|manual)/i)
})
