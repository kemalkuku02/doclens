/** Silent walkthrough of the real test client. No login page or production data is captured. */
import { expect, test, type Page, type Disposable } from '@playwright/test'
import { mkdir, readFile } from 'node:fs/promises'
import { resolve } from 'node:path'
import { example, withStack, verifyWorkbook } from './stack'
import { open, download } from './review-driver'

const output = resolve('../var/release/clips')
const ink = '#102a43'
const mint = '#89f3d9'
const face = "'Inter Variable','Segoe UI',sans-serif"

class Take {
  title?: Disposable
  brand = ''
  constructor(
    public page: Page,
    public chapter: string,
  ) {}
  async start() {
    await this.page.evaluate(() => document.fonts.ready)
    this.brand = await this.page
      .locator('.brand svg')
      .first()
      .evaluate((node) => node.outerHTML)
    await mkdir(output, { recursive: true })
    await this.page.screencast.start({
      path: resolve(output, this.chapter + '.webm'),
      size: { width: 1440, height: 900 },
      quality: 96,
      fps: 25,
    })
    await this.page.screencast.showActions({
      cursor: 'pointer',
      duration: 650,
      style: {
        point: 'width:32px;height:32px;border:3px solid #068f86;border-radius:50%;background:#32cdb942',
        highlight: 'outline:2px solid #0da398;outline-offset:3px;border-radius:8px',
      },
    })
  }
  async overlay(markup: string) {
    const previous = this.title
    this.title = await this.page.screencast.showOverlay(markup)
    await previous?.dispose()
  }
  async caption(text: string) {
    await this
      .overlay(`<div style="font-family:${face};position:fixed;inset:0 0 auto;height:72px;display:flex;align-items:center;padding:0 60px;gap:14px;background:${ink};color:white;box-sizing:border-box">
      ${this.brand}<b style="font-size:24px;letter-spacing:-.6px">DocLens</b>
      <span style="display:inline-grid;place-items:center;width:34px;height:34px;border-radius:9px;color:${ink};font-weight:750;font-size:21px;background:${mint};margin-left:26px">${this.chapter}</span>
      <b style="font-size:23px;font-weight:600;letter-spacing:-.4px">${text}</b>
      <span style="margin-left:auto;font-size:15px;color:#c0d3e2;font-weight:500">Учебные данные</span>
      </div>`)
  }
  async intro() {
    await this
      .overlay(`<div style="font-family:${face};position:fixed;inset:0;background:${ink};color:white;padding:76px 98px;display:flex;flex-direction:column">
      <div style="display:flex;align-items:center;gap:16px;font-weight:700;font-size:32px;letter-spacing:-1px">${this.brand} DocLens<span style="font-size:19px;color:${mint};margin-left:auto;letter-spacing:0;font-weight:500">Учебный пример · 01 / 03</span></div>
      <div style="margin:auto 0">
      <div style="font-weight:500;font-size:24px;letter-spacing:1.6px;color:${mint};margin-bottom:28px">ЗАКАЗ № 42 &nbsp; / &nbsp; 10 НАКОПИТЕЛЕЙ SSD</div>
      <div style="font-weight:710;font-size:88px;line-height:1.13;letter-spacing:-3px">Откуда в счёте<br/>дополнительные <span style="color:${mint}">5 000 ₽?</span></div>
      <div style="margin-top:42px;font-size:30px;font-weight:420;color:#d4e5ef">Сверим заказ с тремя вариантами счёта.</div></div>
      <div style="display:flex;align-items:center;gap:52px;font-weight:550;font-size:22px;border-top:1px solid #36516b;padding-top:32px"><span><b style="color:${mint}">A</b> &nbsp; Совпадение</span><span><b style="color:${mint}">B</b> &nbsp; Ошибка чтения</span><span><b style="color:${mint}">C</b> &nbsp; Изменение цены</span></div>
      </div>`)
    await this.hold(3900)
  }
  async hold(ms: number) {
    await this.page.waitForTimeout(ms)
  }
  async end() {
    await this.page.screencast.stop()
  }
}

for (const scenario of ['A', 'B', 'C'] as const) {
  test('Запись учебного примера ' + scenario, async ({ page }) => {
    await withStack(page, scenario, async () => {
      const take = new Take(page, scenario)
      const click = async (name: string) => page.getByRole('button', { name, exact: true }).click()
      const price = page.getByRole('button', { name: 'Цена по счёту, строка 1' })
      const note = page.locator('.finding-panel')
      if (scenario !== 'A')
        await open(page, scenario === 'C' ? 'invoice-c.pdf' : 'invoice-a.pdf', scenario === 'B')
      await take.start()
      try {
        if (scenario === 'A') {
          await take.intro()
          await take.caption('В заказе десять штук по 5 200 ₽')
          await take.hold(1050)
          await click('Импортировать заказ')
          await take.hold(750)
          await page.getByLabel('Выбрать файл заказа').setInputFiles(example('order-42.xlsx'))
          await expect(page.locator('.preview-table')).toContainText('D-10')
          await take.hold(2300)
          await click('Подтвердить импорт')
          await expect(page.getByRole('dialog')).toHaveCount(0)
          await take.caption('Загружаем PDF и выбираем заказ № 42')
          await take.hold(850)
          await click('Загрузить счета')
          await take.hold(900)
          await page.getByLabel('Выбрать счета').setInputFiles(example('invoice-a.pdf'))
          const link = page.getByRole('link', { name: 'Открыть', exact: true })
          await expect(link).toBeVisible()
          await take.hold(1000)
          await link.click()
          await expect(page.locator('.order-strip .button')).toHaveText('Выбрать заказ', {
            timeout: 30000,
          })
          await take.hold(1100)
          await page.locator('.order-strip .button').click()
          await page.getByRole('radio').check()
          await take.hold(1350)
          await click('Сверить с заказом')
          await expect(page.locator('.order-strip .badge')).toHaveText('Совпало')
          await expect(page.locator('.review-total')).toContainText(/52\s000,00/)
          await take.caption('Суммы совпали — 52 000 ₽. Склад не проверялся')
          await take.hold(1150)
          await price.click()
          await take.hold(3950)
        } else if (scenario === 'B') {
          await take.caption('Симуляция ошибки OCR. Программа прочитала 5 700 ₽')
          await expect(note).toContainText('Симуляция ошибки OCR')
          await take.hold(3500)
          await price.click()
          await expect(page.locator('.evidence polygon[data-active=true]')).toBeVisible()
          await take.caption('В оригинале 5 200 ₽. Исправим прочитанную цену')
          await take.hold(3300)
          await click('Исправить')
          const value = page.getByLabel('Новое значение')
          await take.hold(1000)
          await value.fill('')
          await value.pressSequentially('5 200,00', { delay: 125 })
          await take.hold(600)
          await page
            .getByLabel('Основание')
            .pressSequentially('Сверено с исходной страницей', { delay: 68 })
          await take.hold(1100)
          await click('Сохранить исправление')
          await expect(note).toContainText('Исправлено по оригиналу')
          await expect(page.locator('.order-strip .badge')).toHaveText('Совпало')
          await take.caption('После исправления расхождение исчезло')
          await take.hold(3500)
          await page.getByRole('link', { name: 'История' }).click()
          await expect(page.locator('.audit-list')).toContainText('Сверено с исходной страницей')
          await take.caption('История хранит прежнее значение и основание правки')
          await take.hold(3250)
        } else {
          await take.caption('Теперь поставщик действительно указал 5 700 ₽')
          await expect(note).toContainText('Цена выше на 500 ₽ за шт.')
          await take.hold(3800)
          await price.click()
          await take.caption('На 500 ₽ дороже за штуку. За десять штук — ещё 5 000 ₽')
          await take.hold(3750)
          await click('Цифра прочитана верно')
          await expect(note).toContainText('ещё не согласовано')
          await expect(page.locator('.decision-label')).toHaveText('Ожидает решения')
          await take.caption('Цифру подтвердили. Изменение цены всё ещё требует решения')
          await take.hold(4100)
          await click('Черновик письма')
          await expect(page.getByLabel('Текст уточнения')).toHaveValue(/D-10.*5\s700.*5\s200.*5\s000/)
          await take.caption('Черновик вопроса поставщику можно проверить до отправки')
          await take.hold(4450)
          await click('Назад')
          await take.caption('Выгружаем открытый вопрос и сумму в Excel')
          await take.hold(1000)
          await download(page, 'xlsx', resolve(output, 'C.xlsx'))
          await take.hold(1900)
          await download(page, 'json', resolve(output, 'C.json'))
          const report = JSON.parse(await readFile(resolve(output, 'C.json'), 'utf8'))
          expect(report.open_questions).toHaveLength(1)
          expect(report.amounts.total_delta).toBe('5000.00')
          verifyWorkbook(resolve(output, 'C.xlsx'), resolve(output, 'C.json'))
          await take.caption('5 000 ₽ остаются на проверке. Решение принимает закупщик')
          await take.hold(4050)
        }
      } finally {
        await take.end()
      }
    })
  })
}
