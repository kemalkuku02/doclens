import { test, expect } from '@playwright/test'
import { withStack, example, proof } from './stack'

test('Две страницы · перенос описания и переходы по оригиналу', async ({ page }) => {
  test.setTimeout(180000)
  await withStack(page, 'pages', async () => {
    await page.getByRole('button', { name: 'Загрузить счета' }).click()
    await page.getByLabel('Выбрать счета').setInputFiles(example('two-page.pdf'))
    await page.getByRole('link', { name: 'Открыть', exact: true }).click()
    const first = page.getByRole('button', { name: 'Наименование, строка 1' })
    await expect(first).toHaveText('Кабель для помещения', { timeout: 30000 })
    await first.click()
    await expect(page.getByAltText('Оригинал, страница 1')).toBeVisible()
    await page.getByRole('button', { name: 'На странице 2' }).click()
    const second = page.getByAltText('Оригинал, страница 2')
    await expect(second).toBeVisible()
    const mark = page.locator('.evidence polygon[data-active=true]').first()
    await expect(mark).toBeVisible()
    await mark.click()
    await expect(second).toBeVisible()
    await expect(page.getByRole('heading', { name: 'Наименование' })).toBeFocused()
    await proof(page, 'boundary')
    await page.getByRole('button', { name: 'Цена по счёту, строка 1' }).click()
    await expect(page.getByAltText('Оригинал, страница 1')).toBeVisible()
    await page.getByRole('button', { name: 'Цена по счёту, строка 2' }).click()
    await expect(second).toBeVisible()
    await expect(page.getByRole('button', { name: /Все позиции/ })).toContainText('2')
  })
})
