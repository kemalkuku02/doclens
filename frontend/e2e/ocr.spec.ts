import { test, expect } from '@playwright/test'
import { withStack, example, proof } from './stack'

test('CPU OCR · скан, цена и область на оригинале', async ({ page }) => {
  test.setTimeout(180000)
  await withStack(page, 'scan', async () => {
    await page.getByRole('button', { name: 'Загрузить счета' }).click()
    await page.getByLabel('Выбрать счета').setInputFiles(example('scan-a.png'))
    await page.getByRole('link', { name: 'Открыть', exact: true }).click()
    const price = page.getByRole('button', { name: 'Цена по счёту, строка 1' })
    await expect(price).toBeVisible({ timeout: 95000 })
    await expect(price).toHaveText(/5\s200,00/)
    await price.click()
    const evidence = page.locator('.evidence polygon[data-active=true]').first()
    await expect(evidence).toBeVisible()
    const points = (await evidence.getAttribute('points'))!.split(/[,\s]+/).map(Number)
    expect(points).toHaveLength(8)
    for (let i = 0; i < points.length; i++) {
      expect(points[i]).toBeGreaterThan(i % 2 ? 0.43 : 0.54)
      expect(points[i]).toBeLessThan(i % 2 ? 0.56 : 0.84)
    }
    await expect(page.getByAltText('Оригинал, страница 1')).toBeVisible()
    await expect(page.locator('main')).not.toContainText('Симуляция ошибки OCR')
    await expect(page.getByText(/Цифры со скана или фото нужно сверить/)).toBeVisible()
    await expect(page.getByRole('button', { name: 'Принять решение' })).toHaveCount(0)
    await proof(page, 'scan-price')
    await page.getByRole('button', { name: 'Оспорить счёт' }).click()
    const dialog = page.getByRole('dialog')
    await expect(dialog.getByLabel('Причина спора')).toBeVisible()
    await expect(dialog.getByRole('button', { name: /согласова/i })).toHaveCount(0)
    await expect(dialog.getByRole('button', { name: 'Подтвердить спор' })).toBeDisabled()
    await page.keyboard.press('Escape')
    await expect(dialog).toHaveCount(0)
    await page.getByRole('button', { name: 'Цифра прочитана верно' }).click()
    await expect(page.locator('.finding-panel')).toContainText('Прочтение подтверждено')
    await expect(page.locator('.decision-label')).toHaveText('Ожидает решения')
  })
})
