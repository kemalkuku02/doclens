import { test, expect } from '@playwright/test'
import { readFile } from 'node:fs/promises'
import { withStack, example, proof } from './stack'

test('Дубли · два артикула, явный выбор строки и связь с копией', async ({ page }) => {
  test.setTimeout(180000)
  await withStack(page, 'duplicate', async () => {
    const click = (name: string) => page.getByRole('button', { name, exact: true }).click()
    await click('Импортировать заказ')
    await page.getByLabel('Выбрать файл заказа').setInputFiles(example('repeated.xlsx'))
    await expect(page.getByRole('alert')).toContainText('I3')
    await click('Сохранить отдельными строками')
    await expect(page.locator('.preview-table tbody tr')).toHaveCount(2)
    await click('Подтвердить импорт')
    await click('Загрузить счета')
    await page.getByLabel('Выбрать счета').setInputFiles(example('invoice-a.pdf'))
    await page.getByRole('link', { name: 'Открыть', exact: true }).click()
    await page.locator('.order-strip .button').click()
    await page.getByRole('radio').check()
    await click('Сверить с заказом')
    await click('Сопоставить вручную')
    await page.getByRole('radio', { name: /Строка Excel 3/ }).check()
    await page.getByLabel('Основание').fill('Сверено со второй позицией заказа')
    await page.getByRole('checkbox', { name: /Сверено/ }).check()
    await proof(page, 'manual')
    await click('Сохранить выбор')
    await expect(page.locator('.finding-panel')).toContainText('Позиция заказа отсутствует в счёте')
    const original = page.url()
    await page.getByRole('link', { name: 'Входящие', exact: true }).first().click()
    await click('Загрузить счета')
    const bytes = await readFile(example('invoice-a.pdf'))
    await page
      .getByLabel('Выбрать счета')
      .setInputFiles({
        name: 'second.pdf',
        mimeType: 'application/pdf',
        buffer: Buffer.concat([bytes, Buffer.from('\n% copy\n')]),
      })
    await page.getByRole('link', { name: 'Открыть', exact: true }).click()
    await click('Сравнить версии')
    await page.getByRole('radio', { name: /Связать как копию/ }).check()
    await page.getByLabel('Основание').fill('Повторная отправка одного счёта')
    await page.getByRole('checkbox', { name: /Сверено/ }).check()
    await proof(page, 'duplicates')
    await click('Сохранить выбор')
    await page.getByRole('link', { name: /Копия · открыть/ }).click()
    await expect(page).toHaveURL(original)
  })
})
