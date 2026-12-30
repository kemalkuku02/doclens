import { readFile } from 'node:fs/promises'
import { createHash } from 'node:crypto'
import { size, fits, responsiveProof } from './responsive'
import { test, expect, type Page } from '@playwright/test'
import { download } from './review-driver'
import { action, inboxLink, openStock, stockOrder, importLot } from './stock-driver'
import { example, proof, verifyWorkbook, withStack } from './stack'
import { audit } from './access'

async function report(page: Page, tag: string) {
  const json = test.info().outputPath(tag + '.json')
  const xlsx = test.info().outputPath(tag + '.xlsx')
  await download(page, 'json', json)
  await download(page, 'xlsx', xlsx)
  verifyWorkbook(xlsx, json)
  return JSON.parse(await readFile(json, 'utf8'))
}

test.beforeEach(({ page }) => {
  test.setTimeout(180000)
  page.setDefaultTimeout(15000)
})
test('D · частичная поставка, пополнение, согласование и отмена', async ({ page }) => {
  await withStack(page, 'D', async () => {
    await stockOrder(page)
    await importLot(page)
    await openStock(page, 'invoice-a.pdf')
    const panel = page.getByRole('region', { name: 'Покрытие по партиям' })
    await expect(panel).toContainText('2 шт. без подтверждения приёмки')
    await expect(panel).toContainText('Принято 8 из 10')
    await expect(action(page, 'Принять решение')).toHaveCount(0)
    await expect(page.locator('.review-sum')).toContainText(/10\s400,00/)
    await expect(panel.getByRole('link', { name: /GR-8.*строка 2/ })).toHaveAttribute(
      'href',
      /receipts\/.*\/original$/,
    )
    await audit(page, 'Неполная приёмка')
    await proof(page, 'warehouse-d')
    const first = await report(page, 'short')
    expect(first.stock[0].receipt_available).toBe(8)
    await expect(page.getByRole('columnheader', { name: 'Свободно на складе' })).toBeVisible()
    await expect(page.getByRole('cell', { name: '8 шт' })).toBeVisible()
    const file = page.waitForEvent('download')
    await panel.getByRole('link', { name: /GR-8.*строка 2/ }).click()
    const original = test.info().outputPath('posted-gr8.xlsx')
    await (await file).saveAs(original)
    expect(
      createHash('sha256')
        .update(await readFile(original))
        .digest('hex'),
    ).toBe(first.source_hashes.receipts[0])
    expect(first.amounts.total_delta).toBe('10400.00')
    expect(first.allocation_plan).toEqual([])
    await action(page, 'Добавить приёмку').click()
    await page.getByLabel('Выбрать файл приёмки').setInputFiles(example('receipt-2.xlsx'))
    await expect(page.getByRole('dialog')).toContainText('GR-2')
    await action(page, 'Провести приёмку').click()
    await expect(panel).toContainText('План распределения')
    await expect(panel).toContainText('GR-2')
    await expect(page.locator('.decision-label')).toHaveText('Ожидает решения')
    await proof(page, 'warehouse-plan')
    const next = await report(page, 'plan')
    expect(next.allocation_plan.map((a: { qty: number }) => a.qty)).toEqual([8, 2])
    expect(next.check_id).not.toBe(first.check_id)
    expect(next.decisions).toEqual([])
    await action(page, 'Принять решение').click()
    const dialog = page.getByRole('dialog')
    await expect(dialog).toContainText('GR-8')
    await expect(dialog).toContainText('GR-2')
    await audit(page, 'Проверка плана')
    await action(page, 'Подтвердить согласование').click()
    await expect(dialog).toHaveCount(0)
    await expect(panel).toContainText('Распределено по решению')
    const saved = await report(page, 'accepted')
    expect(saved.decisions[0].allocations.map((a: { qty: number }) => a.qty)).toEqual([8, 2])
    await action(page, 'Отменить решение').click()
    await expect(action(page, 'Подтвердить отмену')).toBeDisabled()
    await page.getByLabel('Причина отмены').fill('Отмена обеих партий для проверки')
    await action(page, 'Подтвердить отмену').click()
    await expect(dialog).toHaveCount(0)
    await expect(panel).toContainText('Распределение отменено')
    const undone = await report(page, 'reversed')
    expect(undone.decisions[1].reversals).toHaveLength(2)
    await page.goto(new URL('/checks/' + first.check_id, page.url()).href)
    await expect(panel).toContainText('Принято 8 из 10')
    await expect(action(page, 'Принять решение')).toHaveCount(0)
    await expect(action(page, 'Добавить приёмку')).toHaveCount(0)
    const previous = await report(page, 'old')
    expect(previous.stock).toEqual(first.stock)
    expect(previous.freshness).toBe('superseded')
  })
})

test('E · рост цены отдельно от неподтверждённого количества', async ({ page }) => {
  await withStack(page, 'E', async () => {
    await stockOrder(page)
    await importLot(page)
    await openStock(page, 'invoice-c.pdf')
    const panel = page.getByRole('region', { name: 'Покрытие по партиям' })
    await expect(panel).toContainText(/4\s000,00/)
    await expect(panel).toContainText(/11\s400,00/)
    await expect(page.locator('.review-sum')).toContainText(/15\s400,00/)
    await expect(action(page, 'Принять решение')).toHaveCount(0)
    const document = await report(page, 'combined')
    expect(document.lines[0].amounts).toEqual({
      price_delta: '4000.00',
      quantity_delta: '11400.00',
      total_delta: '15400.00',
    })
    await proof(page, 'warehouse-e')
    await action(page, 'Черновик письма').click()
    await expect(page.getByLabel('Текст уточнения')).toHaveValue(
      /4\s000 ₽[\s\S]*11\s400 ₽[\s\S]*15\s400 ₽/,
    )
    await page.keyboard.press('Escape')
    await expect(page.locator('.toast')).toHaveCount(0)
    for (const [w, h] of [
      [1440, 900],
      [1024, 768],
      [390, 844],
    ] as const) {
      for (const zoom of [1, 2]) {
        await size(page, w, h, zoom)
        const state = 'warehouse-' + w + '-' + zoom * 100
        await fits(page, state)
        await expect(panel).toBeVisible()
        await expect(panel.getByRole('link', { name: /GR-8.*строка 2/ })).toBeVisible()
        await responsiveProof(page, state, w)
        if (zoom === 1) await audit(page, state)
        await action(page, 'Добавить приёмку').press('Enter')
        await expect(page.getByRole('dialog')).toBeVisible()
        await fits(page, 'Загрузка приёмки ' + state)
        await page.keyboard.press('Escape')
        await expect(action(page, 'Добавить приёмку')).toBeFocused()
      }
    }
  })
})

async function returnPart(page: Page, quantity: string, conflict: boolean) {
  const lot = page.getByRole('region', { name: 'Приёмка GR-8' })
  await lot.getByRole('button', { name: 'Оформить возврат' }).click()
  await page.getByLabel('Номер возврата').fill('В-17')
  await page.getByLabel('Количество, шт').fill(quantity)
  await page.getByLabel('Причина').fill('Повреждение упаковки')
  if (conflict) {
    await expect(action(page, 'Зарегистрировать возврат')).toBeDisabled()
    await page.getByRole('checkbox', { name: /Возврат затронет/ }).check()
  }
  await action(page, 'Зарегистрировать возврат').click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(lot).toContainText('В-17')
}

test('Две вкладки · новая сверка после отказа по устаревшему плану', async ({ page }) => {
  await withStack(page, 'D', async () => {
    await stockOrder(page)
    await importLot(page)
    const stockUrl = page.url()
    await openStock(page, 'invoice-6.pdf')
    await action(page, 'Принять решение').click()
    const dialog = page.getByRole('dialog')
    await expect(dialog).toContainText('GR-8')
    const second = await page.context().newPage()
    try {
      second.setDefaultTimeout(15000)
      await second.goto(stockUrl)
      await returnPart(second, '3', false)
      await expect(second.locator('.stock-free')).toHaveText('5 шт')
      const pending = page.waitForResponse((r) => r.url().endsWith('/decisions'))
      await action(page, 'Подтвердить согласование').click()
      const rejected = await pending
      expect(rejected.status()).toBe(409)
      expect((await rejected.json()).error.code).toBe('STALE_ALLOCATION')
      await expect(dialog).toContainText('Остатки изменились')
      await expect(action(page, 'Подтвердить согласование')).toBeDisabled()
      await action(page, 'Сравнить версии').click()
      await expect(dialog).toContainText('План устарел')
      await proof(page, 'warehouse-stale')
      await action(page, 'Пересчитать по текущим остаткам').click()
      await expect(dialog).toContainText('На складе свободно 5')
      await expect(action(page, 'Подтвердить согласование')).toHaveCount(0)
      await page.keyboard.press('Escape')
      await expect(page.locator('.allocation-panel')).toContainText('1 шт. без подтверждения приёмки')
      const doc = await report(page, 'fresh')
      expect(doc.stock[0].receipt_available).toBe(5)
      expect(doc.decisions).toEqual([])
      expect(doc.allocation_plan).toEqual([])
    } finally {
      await second.close()
    }
  })
})

test('Нет накладной, срез на дату и пересмотр после возврата', async ({ page }) => {
  await withStack(page, 'D', async () => {
    await stockOrder(page)
    await openStock(page, 'invoice-6.pdf')
    const panel = page.getByRole('region', { name: 'Покрытие по партиям' })
    await expect(panel).toContainText('Нет данных склада')
    await expect(page.locator('.review-sum')).toContainText('Частично проверено')
    const unknown = await report(page, 'none')
    expect(unknown.stock[0].receipt_available).toBeNull()
    await action(page, 'Добавить приёмку').click()
    await page.getByLabel('Выбрать файл приёмки').setInputFiles(example('receipt-8.xlsx'))
    await action(page, 'Провести приёмку').click()
    await expect(panel).toContainText('План распределения')
    const live = page.url()
    await action(page, 'На дату').click()
    await action(page, 'Показать срез').click()
    await expect(page).toHaveURL(/\/checks\//)
    await expect(action(page, 'Принять решение')).toHaveCount(0)
    await expect(panel).toContainText('Остатки на дату')
    const frozen = await report(page, 'detached')
    expect(frozen.historical).toBe(true)
    expect(frozen.stock[0].receipt_available).toBe(8)
    await page.goto(live)
    await action(page, 'Принять решение').click()
    await action(page, 'Подтвердить согласование').click()
    await expect(panel).toContainText('Распределено по решению')
    await panel.getByRole('link', { name: 'Приёмки и остатки' }).click()
    await expect(page.locator('.lot-movement')).toContainText('Счёт № 149 · 6 шт')
    await returnPart(page, '3', true)
    await expect(page.locator('.lot')).toContainText('Свободно -1 шт')
    await page.getByRole('link', { name: 'Перейти к решению' }).click()
    await expect(panel).toContainText('Согласование требует пересмотра')
    await expect(panel).toContainText('Остаток −1 шт')
    await expect(page.locator('.decision-label')).toHaveText('Согласован')
    await proof(page, 'warehouse-return')
    await audit(page, 'Предупреждение на согласованном счёте')
    const warned = await report(page, 'alert')
    expect(warned.stock_warnings[0].available).toBe(-1)
    await expect(page.getByText('Нет расхождений')).toHaveCount(0)
    await expect(page.getByRole('columnheader', { name: 'Остаток при сверке' })).toBeVisible()
    await inboxLink(page).click()
    await action(page, 'Фильтры').click()
    await page.getByRole('combobox', { name: 'Статус', exact: true }).selectOption('stock_review')
    await expect(page).toHaveURL(/status=stock_review/)
    const row = page.getByRole('row').filter({ hasText: '№ 149' })
    await expect(row).toContainText('Возврат · пересмотр')
    await expect(row).toContainText('Согласован')
    await expect(row).not.toContainText('Совпало')
    const filters = page.locator('.extra-filters')
    expect(
      await filters
        .locator('input,select')
        .evaluateAll((nodes) => new Set(nodes.map((n) => n.getBoundingClientRect().top)).size),
    ).toBe(1)
    await audit(page, 'Складские предупреждения во входящих')
    await proof(page, 'warehouse-inbox')
    for (const width of [1024, 390, 195, 1440]) {
      await page.setViewportSize({ width, height: 900 })
      await fits(page, 'Фильтры ' + width)
      await expect(row).toContainText('Возврат · пересмотр')
    }
    await row.getByRole('link', { name: '№ 149' }).click()
    await expect(page).toHaveURL(live)
    await expect(panel).toContainText('Согласование требует пересмотра')
    await action(page, 'Отменить решение').click()
    await page.getByLabel('Причина отмены').fill('Возврат израсходовал согласованное количество')
    await action(page, 'Подтвердить отмену').click()
    await expect(panel).toContainText('Распределение отменено')
    await expect(panel).not.toContainText('требует пересмотра')
    await page.getByRole('link', { name: 'История', exact: true }).click()
    await expect(page.getByText('Пересмотр после возврата')).toBeVisible()
    await expect(page.getByText('Сверка на дату')).toBeVisible()
    await page.goto(live)
    await page.getByRole('link', { name: 'Приёмки и остатки' }).click()
    await expect(page.locator('.stock-free')).toHaveText('5 шт')
    await expect(page.locator('.lot-movement')).toContainText('Отменено')
    await page.getByRole('link', { name: /После согласования/ }).click()
    await expect(page.locator('.stock-free')).toHaveText('2 шт')
    await expect(page.locator('.lot-movement')).not.toContainText('Отменено')
  })
})

test('Одна партия на два счёта · после сторно остаток пересчитывается для обоих', async ({ page }) => {
  await withStack(page, 'D', async () => {
    await stockOrder(page)
    await importLot(page)
    const panel = page.getByRole('region', { name: 'Покрытие по партиям' })
    const approve = async () => {
      await action(page, 'Принять решение').click()
      await action(page, 'Подтвердить согласование').click()
      await expect(panel).toContainText('Распределено по решению')
    }
    await openStock(page, 'invoice-6.pdf')
    await approve()
    await openStock(page, 'invoice-4.pdf')
    await expect(panel).toContainText('2 шт. без подтверждения приёмки')
    await expect(panel).toContainText('Покрыто 2 из 4')
    await action(page, 'Добавить приёмку').click()
    await page.getByLabel('Выбрать файл приёмки').setInputFiles(example('receipt-2.xlsx'))
    await action(page, 'Провести приёмку').click()
    await expect(panel).toContainText('План распределения')
    await expect(panel.locator('.alloc-lot')).toHaveCount(2)
    await approve()
    const saved = await report(page, 'second')
    expect(saved.stock[0].allocated_qty).toBe(6)
    expect(saved.decisions[0].allocations.map((a: { qty: number }) => a.qty)).toEqual([2, 2])
    await panel.getByRole('link', { name: 'Приёмки и остатки' }).click()
    const shared = page.getByRole('region', { name: 'Приёмка GR-8' })
    await expect(shared.locator('.lot-movement')).toHaveCount(2)
    await expect(page.locator('.stock-free')).toHaveText('0 шт')
    await returnPart(page, '3', true)
    await expect(page.locator('.stock-free')).toHaveText('-3 шт')
    const inbox = inboxLink(page)
    await inbox.click()
    await expect(page.getByText('Возврат · пересмотр')).toHaveCount(2)
    // Reopen the second approval before reversing the first. Its warning is now in the browser cache.
    await page.getByRole('link', { name: '№ 150' }).click()
    await expect(panel).toContainText('Согласование требует пересмотра')
    await inbox.click()
    await page.getByRole('link', { name: '№ 149' }).click()
    await action(page, 'Отменить решение').click()
    await page.getByLabel('Причина отмены').fill('Изменилось количество по первой приёмке')
    await action(page, 'Подтвердить отмену').click()
    await expect(panel).toContainText('Распределение отменено')
    await inbox.click()
    await expect(page.getByRole('row').filter({ hasText: '№ 149' })).toContainText('Изменились остатки')
    await expect(page.getByText('Возврат · пересмотр')).toHaveCount(0)
    await page.getByRole('link', { name: '№ 150' }).click()
    await expect(panel).toContainText('Распределено по решению')
    await expect(panel).not.toContainText('требует пересмотра')
    await panel.getByRole('link', { name: 'Приёмки и остатки' }).click()
    await expect(page.locator('.stock-free')).toHaveText('3 шт')
    await expect(shared.locator('.lot-movement').filter({ hasText: '№ 149' })).toContainText('Отменено')
    await expect(shared.locator('.lot-movement').filter({ hasText: '№ 150' })).toContainText(
      'Согласовано',
    )
    await proof(page, 'warehouse-shared')
  })
})
