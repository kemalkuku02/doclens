import { writeFile, mkdir } from 'node:fs/promises'
import { resolve } from 'node:path'
import AxeBuilder from '@axe-core/playwright'
import { test, expect, type Page } from '@playwright/test'
import { withStack, example, proof } from './stack'

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
async function audit(page: Page, state: string) {
  const result = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
    .analyze()
  const failures = result.violations.map((v) => [
    v.id,
    v.nodes.slice(0, 3).map((n) => [n.target.join(' '), n.failureSummary]),
  ])
  expect.soft(failures, state).toEqual([])
}
const sessions = new WeakMap<Page, import('@playwright/test').CDPSession>()
async function size(page: Page, width: number, height: number, zoom: number) {
  // Chrome page zoom divides the CSS layout viewport and changes devicePixelRatio.
  let cdp = sessions.get(page)
  if (!cdp) {
    cdp = await page.context().newCDPSession(page)
    sessions.set(page, cdp)
  }
  await page.setViewportSize({ width: Math.floor(width / zoom), height: Math.floor(height / zoom) })
  await cdp.send('Emulation.setDeviceMetricsOverride', {
    width: Math.floor(width / zoom),
    height: Math.floor(height / zoom),
    deviceScaleFactor: zoom,
    mobile: false,
  })
  await page.evaluate(async () => {
    window.scrollTo(0, 0)
    await document.fonts.ready
    await new Promise<void>((r) => requestAnimationFrame(() => requestAnimationFrame(() => r())))
  })
}
async function responsiveProof(page: Page, name: string, expectedWidth: number) {
  // Capture through the same CDP session. A fullPage capture via a different session
  // can restore the default viewport while painting a narrow layout.
  const cdp = sessions.get(page)!
  const { cssContentSize, cssLayoutViewport } = await cdp.send('Page.getLayoutMetrics')
  const { data } = await cdp.send('Page.captureScreenshot', {
    format: 'png',
    captureBeyondViewport: true,
    fromSurface: true,
    clip: { x: 0, y: 0, width: cssLayoutViewport.clientWidth, height: cssContentSize.height, scale: 1 },
  })
  const png = Buffer.from(data, 'base64')
  expect(png.readUInt32BE(16)).toBe(expectedWidth)
  const dir = resolve('..', 'var/evidence/browser')
  await mkdir(dir, { recursive: true })
  await writeFile(resolve(dir, name + '.png'), png)
}
async function fits(page: Page, state: string) {
  const broken = await page.evaluate(() => {
    const problems: string[] = []
    const root = document.documentElement
    if (root.scrollWidth > root.clientWidth + 1)
      problems.push('страница ' + root.scrollWidth + ' / ' + root.clientWidth)
    for (const node of document.querySelectorAll<HTMLElement>(
      '.comparison strong,.read-value strong,.review-sum strong,.review-total strong,.decision-amount,.modal,.field-actions button,.review-actions,.shell-inner,.review-title,.finding-panel,.order-strip,.position-toolbar,.modal-actions,.modal-title,.toast,.audit-list,.review-id',
    )) {
      if (!node.clientWidth) continue
      const box = node.getBoundingClientRect()
      if (node.scrollWidth > node.clientWidth + 1 || box.x < -1 || box.right > root.clientWidth + 1)
        problems.push(
          (node.className || node.innerText.slice(0, 30)) +
            ' ' +
            node.scrollWidth +
            '/' +
            node.clientWidth +
            ' x=' +
            Math.round(box.x),
        )
    }
    return problems
  })
  expect.soft(broken, state).toEqual([])
}

async function setup(page: Page) {
  await expect(page.getByRole('heading', { name: 'Здесь появятся счета' })).toBeVisible()
  await audit(page, 'Входящие без счетов')
  await button(page, 'Импортировать заказ').click()
  await page.getByLabel('Выбрать файл заказа').setInputFiles(example('order-42.xlsx'))
  await button(page, 'Подтвердить импорт').click()
  await button(page, 'Загрузить счета').click()
  await page.getByLabel('Выбрать счета').setInputFiles(example('invoice-c.pdf'))
  await page.getByRole('link', { name: 'Открыть', exact: true }).click()
  await expect(page.locator('.order-strip .button')).toBeVisible({ timeout: 30000 })
  await page.locator('.order-strip .button').click()
  await page.getByRole('radio').check()
  await button(page, 'Сверить с заказом').click()
  await expect(page.locator('.order-strip')).toContainText('Расхождения')
  await page.locator('.paper img:visible').evaluate((image) => (image as HTMLImageElement).decode())
}

test('Верстка, масштаб, клавиатура и возврат после потери ответа', async ({ page }) => {
  test.setTimeout(240000)
  await withStack(page, 'C', async () => {
    await setup(page)
    await expect(page.locator('.toast')).toHaveCount(0)
    for (const [w, h] of [
      [1440, 900],
      [1024, 768],
      [390, 844],
    ] as const) {
      for (const z of [1, 2]) {
        await size(page, w, h, z)
        const state = `review-${w}-${z * 100}`
        expect.soft(await page.evaluate(() => innerWidth), state).toBe(w / z)
        await expect(button(page, 'Исправить')).toBeVisible()
        await expect(button(page, 'Принять решение')).toBeVisible()
        await fits(page, state)
        await responsiveProof(page, state, w)
        if (z === 1) await audit(page, state)
        if (w / z <= 1024) {
          await button(page, 'На странице 1').press('Enter')
          await expect(page.locator('.paper img:visible')).toBeVisible()
          await fits(page, 'Оригинал ' + state)
          await expect
            .soft(page.locator('.page-scroll'), 'Фокус на области оригинала')
            .toBeFocused({ timeout: 450 })
          await page.locator('.evidence polygon[data-active=true]').first().press('Enter')
          await expect(page.locator('#field-heading')).toBeFocused()
        }
        await button(page, 'Принять решение').click()
        await expect(page.getByRole('dialog')).toBeVisible()
        await fits(page, 'Подтверждение ' + state)
        await expect(button(page, 'Подтвердить согласование')).toBeDisabled()
        if (w === 390 && z === 1) await audit(page, 'Решение на телефоне')
        await page.keyboard.press('Escape')
        await expect(button(page, 'Принять решение')).toBeFocused()
      }
    }
    await size(page, 1440, 900, 1)
    const edit = button(page, 'Исправить')
    await edit.press('Enter')
    const input = page.getByLabel('Новое значение')
    await expect(input).toBeFocused()
    await input.fill('5200,00')
    await page.keyboard.press('Tab')
    await expect(page.getByLabel('Основание')).toBeFocused()
    await page.keyboard.press('Shift+Tab')
    await expect(input).toBeFocused()
    await page.keyboard.press('Escape')
    await expect(page.getByRole('dialog')).toContainText('Введённые данные не сохранятся')
    await button(page, 'Удалить черновик').click()
    await expect(edit).toBeFocused()
    const second = await page.context().newPage()
    await second.goto(page.url())
    await button(second, 'Исправить').press('Enter')
    await second.getByLabel('Новое значение').fill('5300,00')
    await second.getByLabel('Основание').fill('Черновик второй вкладки')
    const keys: string[] = []
    await page.route('**/fields/*/correct', async (route) => {
      keys.push(route.request().headers()['idempotency-key']!)
      if (keys.length === 1) {
        const completed = await route.fetch()
        expect(completed.ok()).toBe(true)
        await route.abort('connectionreset')
      } else await route.continue()
    })
    await edit.press('Enter')
    await input.fill('5200,00')
    await page.getByLabel('Основание').fill('Учебное исправление для проверки истории')
    await input.press('Enter')
    await expect(page.locator('.finding-panel')).toContainText('Исправлено по оригиналу')
    expect(keys).toHaveLength(2)
    expect(keys[0]).toBeTruthy()
    expect(keys[1]).toBe(keys[0])
    await expect(page.locator('.decision-label')).toHaveText('Ожидает решения')
    await second.getByLabel('Новое значение').press('Enter')
    await expect(second.getByRole('dialog')).toContainText('Есть новая версия')
    await expect(button(second, 'Сохранить исправление')).toBeDisabled()
    await button(second, 'Перечитать и сравнить').press('Enter')
    await expect(second.getByRole('dialog')).toContainText(/Сейчас в счёте 5\s200,00/)
    await expect(second.getByLabel('Новое значение')).toHaveValue('5300,00')
    await expect(second.getByLabel('Основание')).toHaveValue('Черновик второй вкладки')
    await second.keyboard.press('Escape')
    await button(second, 'Удалить черновик').click()
    await second.close()
    await page.getByRole('link', { name: 'История' }).click()
    await page.reload()
    await expect(page.locator('.audit-list')).toBeVisible()
    await expect(page.getByText('Исправлено поле', { exact: true })).toHaveCount(1)
    await audit(page, 'История')
    await size(page, 390, 844, 1)
    await fits(page, 'История на телефоне')
    await button(page, 'Сравнить с предыдущей').first().press('Enter')
    await expect(page.getByRole('table', { name: 'Сравнение версий' })).toContainText('Исправлено')
    await audit(page, 'Сравнение')
    await page.keyboard.press('Escape')
    await expect(button(page, 'Сравнить с предыдущей').first()).toBeFocused()
    await page.getByRole('link', { name: 'Открыть снимок' }).nth(1).click()
    await page.reload()
    await expect(page.locator('.order-strip')).toContainText('только чтение')
    await expect(page.locator('.review-sum')).toContainText(/5\s000,00/)
    await expect(button(page, 'Принять решение')).toHaveCount(0)
    await expect(button(page, 'Исправить')).toHaveCount(0)
    await fits(page, 'Снимок на телефоне')
    await audit(page, 'Снимок')
    const snapshot = '**/api/v1/checks/' + page.url().split('/').at(-1)
    await page.route(
      snapshot,
      (route) =>
        route.fulfill({
          status: 403,
          headers: { 'X-Request-ID': 'test-denied' },
          json: { error: { code: 'ACCESS_DENIED', message: 'Нет доступа к снимку' } },
        }),
      { times: 1 },
    )
    await page.reload()
    await expect(page.getByRole('alert')).toContainText('Нет доступа к снимку')
    await expect(page.getByRole('alert')).toContainText('test-denied')
    await expect(page.locator('.review-total')).toHaveCount(0)
    await page.route(snapshot, (route) => route.abort('connectionreset'), { times: 1 })
    await button(page, 'Повторить').press('Enter')
    await expect(page.getByRole('alert')).toContainText('Сервис недоступен')
    await page.route(
      snapshot,
      async (route) => {
        const response = await route.fetch()
        const json = await response.json()
        json.check.is_partial = true
        json.invoice.supplier_name =
          'Торгово-производственное объединение «' + 'ДлинноеНаименование'.repeat(12) + '»'
        json.invoice.number = 'СчётПоставщика'.repeat(6)
        json.invoice.total = '123456789012.34'
        await route.fulfill({ response, json })
      },
      { times: 1 },
    )
    await button(page, 'Повторить').press('Enter')
    await expect(page.locator('.review-sum')).toHaveText('Частично проверено')
    await expect(page.locator('.review-total')).toContainText(/123\s456\s789\s012,34/)
    await fits(page, 'Длинные строки и частичная сверка')
    await page.reload()
    await expect(page.locator('.review-sum')).toContainText(/5\s000,00/)
    await page.goto(new URL('/orders', page.url()).href)
    await expect(page.locator('tbody tr').first()).toBeVisible()
    await audit(page, 'Заказы')
    await page.goto(new URL('/settings', page.url()).href)
    await expect(page.getByRole('heading', { name: /Настройки/ })).toBeVisible()
    await audit(page, 'Настройки')
  })
})

test('1000 позиций · фильтр, номер строки и точная подсветка на 20-й странице', async ({ page }) => {
  test.setTimeout(240000)
  await withStack(page, 'large', async () => {
    const pages = new Set<string>()
    page.on('request', (req) => {
      if (req.url().includes('/pages/')) pages.add(req.url().split('/').at(-1)!)
    })
    await button(page, 'Загрузить счета').click()
    await page.getByLabel('Выбрать счета').setInputFiles(example('positions-1000.pdf'))
    await page.getByRole('link', { name: 'Открыть', exact: true }).click()
    await expect(page.locator('.positions-table')).toHaveAttribute('aria-rowcount', '1001', {
      timeout: 120000,
    })
    expect(await page.locator('tbody tr').count()).toBeLessThan(80)
    await page.getByLabel('Найти позицию').fill('R-0999')
    await page
      .getByRole('button', { name: /^1\s999,00\s₽ · Цена по счёту, строка 999$/ })
      .press('Enter')
    await expect(page.getByAltText('Оригинал, страница 20')).toBeVisible()
    const active = page.locator('.evidence polygon[data-active=true]')
    await expect(active).toHaveCount(1)
    await expect(active).toHaveAttribute('aria-description', /Строка 999.*1999,00/)
    await expect(active).toBeInViewport()
    await page.getByLabel('Найти позицию').fill('')
    await expect(
      page.getByRole('button', { name: /^1\s999,00\s₽ · Цена по счёту, строка 999$/ }),
    ).toHaveClass(/selected/)
    await expect(page.locator('.current-line')).toContainText('R-0999')
    await expect(page.locator('.review-total')).toContainText(/1\s500\s500,00/)
    await expect(page.locator('.paper img:visible')).toBeVisible()
    await page.locator('.paper img:visible').evaluate((image) => (image as HTMLImageElement).decode())
    const selected = page.locator('.current-line .selected')
    await expect
      .poll(
        () =>
          selected.evaluate((element) => {
            const rect = element.getBoundingClientRect()
            const box = element.closest('.position-scroll')!.getBoundingClientRect()
            const header = element.closest('table')!.querySelector('th')!.getBoundingClientRect()
            return (
              rect.top >= header.bottom - 1 &&
              rect.bottom <= box.bottom + 1 &&
              element.contains(
                document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2),
              )
            )
          }),
        { timeout: 2500, message: 'Выбранная цена видна в прокручиваемой таблице ниже заголовка' },
      )
      .toBe(true)
    await proof(page, 'large-review')
    expect([...pages].sort()).toEqual(['1', '19', '2', '20'])
    await page.reload()
    await expect(page.locator('.positions-table')).toHaveAttribute('aria-rowcount', '1001')
  })
})
