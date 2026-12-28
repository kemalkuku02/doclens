import { test, expect } from '@playwright/test'
import { readFile } from 'node:fs/promises'
import { withStack, example, proof } from './stack'

test('Пакет · два результата, изолированный повтор и обязательная разница при 0%', async ({ page }) => {
  test.setTimeout(180000)
  await withStack(page, 'C', async () => {
    const click = (name: string) => page.getByRole('button', { name, exact: true }).click()
    await click('Импортировать заказ')
    await page.getByLabel('Выбрать файл заказа').setInputFiles(example('order-42.xlsx'))
    await click('Подтвердить импорт')
    await expect(page.getByRole('dialog')).toHaveCount(0)
    const submissions: string[][] = []
    let jobReads = 0
    page.on('response', async (r) => {
      const path = new URL(r.url()).pathname
      if (path.startsWith('/api/v1/jobs/') && r.request().method() === 'GET') jobReads++
      if (path === '/api/v1/invoices' && r.request().method() === 'POST' && r.status() === 202) {
        const body = await r.json()
        submissions.push(
          body.items.map(
            (row: { filename: string; item_id: string }) => row.item_id + '/' + row.filename,
          ),
        )
      }
    })
    await click('Загрузить счета')
    const pdf = async (name: string) => ({
      name,
      mimeType: 'application/pdf',
      buffer: await readFile(example(name)),
    })
    await page
      .getByLabel('Выбрать счета')
      .setInputFiles([
        await pdf('invoice-a.pdf'),
        { name: 'bad.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF-1.6\ninvalid') },
        await pdf('invoice-c.pdf'),
      ])
    const dialog = page.getByRole('dialog')
    const items = dialog.locator('.file-result')
    await expect(items).toHaveCount(3, { timeout: 30000 })
    const bad = items.filter({ hasText: 'bad.pdf' })
    await expect(bad).toContainText('повреждён')
    await expect(bad).toContainText('Код обращения')
    await expect(dialog.getByText('Готово', { exact: true })).toHaveCount(2, { timeout: 35000 })
    await proof(page, 'batch')
    const reads = jobReads
    await bad.getByRole('button', { name: 'Повторить' }).click()
    await expect.poll(() => submissions.length).toBe(2)
    expect(submissions[1]).toEqual(['1/bad.pdf'])
    await expect(bad).toContainText('повреждён')
    await bad.getByLabel('Заменить bad.pdf').setInputFiles(example('invoice-a.pdf'))
    await expect.poll(() => submissions.length).toBe(3)
    expect(submissions[2]).toEqual(['1/invoice-a.pdf'])
    await expect(dialog.getByRole('link', { name: 'Открыть', exact: true })).toHaveCount(3)
    await expect(dialog).toContainText('Уже загружен')
    expect(jobReads).toBe(reads)
    await items
      .filter({ hasText: 'invoice-c.pdf' })
      .getByRole('link', { name: 'Открыть', exact: true })
      .click()
    await page.locator('.order-strip .button').click()
    await page.getByRole('radio').check()
    await click('Сверить с заказом')
    await expect(page.locator('.order-strip')).toContainText('Расхождения')
    await click('Очередь проверки')
    await page.getByLabel('Дополнительно проверить').selectOption('0')
    const required = page.getByRole('region', { name: 'Обязательно проверить' })
    await expect(required).toContainText(/\+5\s000,00\s₽/)
    await expect(required).toContainText('Цена выше')
    await expect(page.getByText('Дополнительных полей нет')).toBeVisible()
    await proof(page, 'queue-zero')
    await required.getByRole('button').first().click()
    await expect(page.locator('.finding-panel')).toContainText('Цена выше')
    await expect(page.locator('.evidence polygon[data-active=true]')).toBeVisible()
    await click('Цифра прочитана верно')
    await expect(page.locator('.finding-panel')).toContainText('ещё не согласовано')
    await click('Очередь проверки')
    await expect(required).toContainText(/\+5\s000,00/)
    await click('Закрыть')
    await page.getByRole('link', { name: 'Входящие', exact: true }).first().click()
    await expect(page.locator('tbody tr')).toHaveCount(2)
    await click('Расхождения')
    await expect(page.locator('tbody tr')).toHaveCount(1)
  })
})
