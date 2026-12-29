import { randomBytes } from 'node:crypto'
import { spawnSync } from 'node:child_process'
import { mkdir } from 'node:fs/promises'
import { resolve } from 'node:path'
import { test, expect, type Page } from '@playwright/test'

const root = resolve('..')
const python = resolve(
  root,
  'backend/.venv',
  process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python',
)
export const example = (name: string) => resolve(root, 'var/examples', name)

function command(...args: string[]) {
  const r = spawnSync(python, ['scripts/e2e.py', ...args], {
    cwd: root,
    encoding: 'utf8',
    timeout: 150000,
    windowsHide: true,
    env: { ...process.env, PYTHONUTF8: '1' },
  })
  if (r.error) throw r.error
  if (r.status !== 0) throw new Error(r.stderr || 'Не удалось запустить тестовый стенд')
  return r.stdout.trim()
}

export const verifyWorkbook = (book: string, report: string) => command('verify', book, report)
export async function proof(page: Page, name: string) {
  const dir = resolve(root, 'var/evidence', test.info().title.includes('M1') ? 'M1' : 'browser')
  await mkdir(dir, { recursive: true })
  await page.evaluate(async () => {
    await document.fonts.ready
  })
  await page.screenshot({
    path: resolve(dir, name + '.png'),
    fullPage: true,
    animations: 'disabled',
    style: '.toast-region{visibility:hidden}',
  })
}
export async function withStack(page: Page, scenario: string, fn: () => Promise<void>) {
  const run = randomBytes(6).toString('hex')
  try {
    // Even an interrupted Python launcher can leave an owned database and volumes.
    const startup = command('start', run, scenario)
    const { url, code } = JSON.parse(startup.split(/\r?\n/).at(-1)!) as { url: string; code: string }
    if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(url)) throw Error('Стенд не локальный')
    const external: string[] = [],
      failures: string[] = []
    await page.context().route('**/*', async (route) => {
      const target = new URL(route.request().url())
      if (target.origin !== url) {
        external.push(target.origin)
        return route.abort()
      }
      return route.continue()
    })
    page.on('pageerror', (e) => failures.push(e.message))
    page.on('response', (r) => {
      if (r.status() >= 500) failures.push('HTTP ' + r.status() + ' ' + new URL(r.url()).pathname)
    })
    await page.goto(url + '/inbox')
    await page.getByLabel('Одноразовый код').fill(code)
    await page.getByRole('button', { name: 'Войти', exact: true }).click()
    await expect(page.locator('.demo')).toHaveText('Тест')
    await fn()
    expect(external, 'Внешние обращения браузера').toEqual([])
    expect(failures, 'Ошибки браузера и сервера').toEqual([])
  } finally {
    command('stop', run)
  }
}
