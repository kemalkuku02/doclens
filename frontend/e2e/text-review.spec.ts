import { test, expect } from '@playwright/test'
import { resolve } from 'node:path'
import { readFile } from 'node:fs/promises'
import { withStack, proof, verifyWorkbook } from './stack'

import { open, download } from './review-driver'
for (const scenario of ['A', 'B', 'C'] as const) {
  test('M1 · ' + scenario + ' · от Excel и PDF до истории и отчёта', async ({ page }, info) => {
    test.setTimeout(180000)
    await withStack(page, scenario, async () => {
      await open(page, scenario === 'C' ? 'invoice-c.pdf' : 'invoice-a.pdf', scenario === 'B')
      const issue = page.locator('.finding-panel')
      if (scenario === 'B') {
        await expect(page.locator('.order-strip .badge')).toHaveText('На проверке')
        await expect(issue).toContainText('Симуляция ошибки OCR')
        await page.getByRole('button', { name: 'Цена по счёту, строка 1' }).click()
        await expect(issue).toContainText(/5\s700,00/)
        await expect(page.locator('.evidence polygon[data-active=true]')).toBeVisible()
        await proof(page, 'B-before')
        await page.getByRole('button', { name: 'Исправить', exact: true }).click()
        await page.getByLabel('Новое значение').fill('5 200,00')
        await page.getByLabel('Основание').fill('Сверено с исходной страницей')
        await page.getByRole('button', { name: 'Сохранить исправление' }).click()
        await expect(issue).toContainText('Исправлено по оригиналу')
      }
      const changed = scenario === 'C'
      if (changed) {
        await expect(issue).toContainText('Цена выше на 500 ₽ за шт.')
        await expect(page.locator('.evidence polygon[data-active=true]')).toBeVisible()
        await proof(page, 'C-before')
        await page.getByRole('button', { name: 'Цифра прочитана верно' }).click()
        await expect(issue).toContainText('Прочтение подтверждено')
        await expect(issue).toContainText('ещё не согласовано')
      }
      await expect(page.locator('.order-strip')).toContainText(changed ? 'Расхождения' : 'Совпало')
      await expect(page.locator('.review-sum')).toContainText(changed ? /\+5\s000,00\s₽/ : /0,00\s₽/)
      await expect(page.locator('.decision-label')).toHaveText('Ожидает решения')
      await expect(page.locator('.review-total')).toContainText(changed ? /57\s000,00/ : /52\s000,00/)
      await proof(page, scenario + '-result')
      const json = info.outputPath('report.json'),
        xlsx = info.outputPath('report.xlsx')
      await download(page, 'json', json)
      const report = JSON.parse(await readFile(json, 'utf8'))
      expect(report.amounts.total_delta).toBe(changed ? '5000.00' : '0.00')
      expect(report.invoice.total).toBe(changed ? '57000.00' : '52000.00')
      expect(report.decision_status).toBe('pending')
      expect(report.open_questions).toHaveLength(changed ? 1 : 0)
      if (scenario === 'B') expect(report.diagnostics).toContain('Симуляция ошибки OCR')
      if (changed) expect(report.open_questions[0].code).toBe('PRICE_MISMATCH')
      await download(page, 'xlsx', xlsx)
      verifyWorkbook(resolve(xlsx), resolve(json))
      await page.getByRole('link', { name: 'История' }).click()
      await expect(page.locator('.audit-list')).toBeVisible()
      await page.reload()
      await expect(page.locator('.audit-list')).toContainText('Счёт загружен')
      if (scenario === 'B')
        await expect(page.locator('.audit-list')).toContainText('Сверено с исходной страницей')
      if (changed) await expect(page.locator('.audit-list')).toContainText('Прочтение подтверждено')
      await expect(page.getByRole('link', { name: 'Открыть снимок' }).first()).toHaveAttribute(
        'href',
        '/checks/' + report.check_id,
      )
      await page.getByRole('link', { name: 'Открыть снимок' }).nth(1).click()
      await expect(page.locator('.order-strip')).toContainText('только чтение')
      await expect(page.locator('.field-actions')).toHaveCount(0)
      if (scenario === 'B') {
        await page.getByRole('button', { name: 'Цена по счёту, строка 1' }).click()
        await expect(issue).toContainText(/5\s700,00/)
        await proof(page, 'B-history')
      }
    })
  })
}

test('Согласование, отмена и спор сохраняют сумму и все основания', async ({ page }, info) => {
  test.setTimeout(180000)
  await withStack(page, 'C', async () => {
    await open(page, 'invoice-c.pdf', false)
    const click = (name: string) => page.getByRole('button', { name, exact: true }).click()
    await click('Черновик письма')
    const draft = page.getByLabel('Текст уточнения')
    await expect(draft).toHaveValue(/D-10.*5\s700.*5\s200.*5\s000/)
    await expect(draft).not.toHaveValue(/0000000000/)
    await click('Назад')
    await click('Принять решение')
    const input = page.getByLabel('Основание по вопросу 1')
    await expect(input).toHaveValue('')
    await expect(page.getByRole('button', { name: 'Подтвердить согласование' })).toBeDisabled()
    await input.fill('По допсоглашению от 10 марта')
    await proof(page, 'decision')
    await click('Подтвердить согласование')
    await expect(page.locator('.decision-label')).toHaveText('Согласован')
    await page.reload()
    await expect(page.locator('.decision-note')).toContainText('По допсоглашению от 10 марта')
    await expect(page.locator('.order-strip')).toContainText('Расхождения')
    await expect(page.locator('.review-sum')).toContainText(/5\s000,00/)
    await expect(page.locator('.field-actions')).toHaveCount(0)
    const json = info.outputPath('agreed.json')
    await download(page, 'json', json)
    const report = JSON.parse(await readFile(json, 'utf8'))
    expect(report.open_questions).toHaveLength(0)
    expect(report.findings[0].code).toBe('PRICE_MISMATCH')
    expect(report.decision_version).toBe(1)
    await click('Отменить решение')
    await page.getByLabel('Причина отмены').fill('Требуется проверка основания')
    await click('Подтвердить отмену')
    await expect(page.locator('.decision-label')).toHaveText('Ожидает решения')
    await click('Принять решение')
    await click('Оспорить')
    await page.getByLabel('Причина спора').fill('Нет подписи поставщика')
    await click('Подтвердить спор')
    await expect(page.locator('.decision-label')).toHaveText('Оспорен')
    await page.getByRole('link', { name: 'История' }).click()
    const history = page.locator('.audit-list')
    await expect(history).toContainText('По допсоглашению от 10 марта')
    await expect(history).toContainText('Требуется проверка основания')
    await expect(history).toContainText('Нет подписи поставщика')
    await expect(history.getByRole('link', { name: 'Отчёт на момент решения' })).toHaveCount(3)
    await proof(page, 'decision-history')
  })
})
