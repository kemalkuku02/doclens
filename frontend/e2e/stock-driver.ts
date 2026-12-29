import { expect, type Page } from '@playwright/test'
import { example } from './stack'

export const action = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
export async function stockOrder(page: Page, warehouse = true) {
  await page.getByRole('link', { name: 'Заказы', exact: true }).click()
  await action(page, 'Импортировать заказ').click()
  await page.getByLabel('Выбрать файл заказа').setInputFiles(example('order-42.xlsx'))
  await expect(page.locator('.preview-table')).toContainText('D-10')
  if (warehouse) {
    await page.getByLabel('Режим сверки').selectOption('three_way')
    await expect(action(page, 'Подтвердить импорт')).toBeDisabled()
    await page.getByLabel('Условие оплаты').selectOption('on_receipt')
  }
  await action(page, 'Подтвердить импорт').click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  if (!warehouse) await page.getByRole('link', { name: /Остатки заказа № 42/ }).click()
  await expect(page.getByRole('heading', { name: 'Приёмки и остатки' })).toBeVisible()
}

export async function previewLot(page: Page) {
  await action(page, 'Загрузить приёмку').click()
  await page.getByLabel('Выбрать файл приёмки').setInputFiles(example('receipt-8.xlsx'))
}

export async function importLot(page: Page) {
  await previewLot(page)
  await expect(page.getByRole('dialog')).toContainText('GR-8')
  await action(page, 'Провести приёмку').click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.locator('.lot')).toContainText('GR-8')
}
