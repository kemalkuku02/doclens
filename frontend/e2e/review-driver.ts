import { expect, type Page } from '@playwright/test'
import { example } from './stack'
export async function open(page: Page, file: string, simulated: boolean) {
  await expect(page.getByRole('heading', { name: 'Здесь появятся счета' })).toBeVisible()
  await page.getByRole('button', { name: 'Импортировать заказ' }).click()
  await page.getByLabel('Выбрать файл заказа').setInputFiles(example('order-42.xlsx'))
  await expect(page.locator('.preview-table')).toContainText('D-10')
  await page.getByRole('button', { name: 'Подтвердить импорт' }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await page.getByRole('button', { name: 'Загрузить счета' }).click()
  await page.getByLabel('Выбрать счета').setInputFiles(example(file))
  await page.getByRole('link', { name: 'Открыть', exact: true }).click()
  await expect(page.locator('.order-strip .button')).toHaveText('Выбрать заказ', { timeout: 30000 })
  await expect(page.locator('.order-strip .badge')).toHaveText(simulated ? 'На проверке' : 'Без заказа')
  await page.locator('.order-strip .button').click()
  await page.getByRole('radio').check()
  await page.getByRole('button', { name: 'Сверить с заказом' }).click()
  await expect(page.locator('.order-strip')).toContainText('Заказ № 42')
  await expect(page.locator('.mode-text')).toContainText('Склад не проверялся')
  await expect(page.locator('.paper img:visible')).toBeVisible()
  await page.waitForFunction(
    () => document.querySelector<HTMLImageElement>('.paper img:not([hidden])')?.naturalWidth,
  )
}
export async function download(page: Page, kind: 'json' | 'xlsx', path: string) {
  const event = page.waitForEvent('download')
  await page.locator('a[href$="format=' + kind + '"]').click()
  const file = await event
  expect(file.suggestedFilename()).toMatch(new RegExp('^DocLens-.*[.]' + kind + '$'))
  await file.saveAs(path)
}
