import { expect, test } from '@playwright/test'
import { mkdir, writeFile } from 'node:fs/promises'
import { resolve } from 'node:path'
import { withStack } from './stack'
import { open } from './review-driver'

test('От клика на спорную цену до подсветки на загруженной странице', async ({ page, browser }) => {
  test.setTimeout(180000)
  await withStack(page, 'C', async () => {
    await open(page, 'invoice-c.pdf', false)
    const active = page.locator('.evidence polygon[data-active=true]')
    const qty = page.getByRole('button', { name: 'Количество, строка 1' })
    const price = page.getByRole('button', { name: 'Цена по счёту, строка 1' })
    const samples: number[] = []
    await expect(active).toHaveAttribute('aria-label', 'Цена на странице 1')
    for (let i = 0; i < 36; i++) {
      await qty.click()
      await expect(active).toHaveAttribute('aria-label', 'Количество на странице 1')
      await price.evaluate((el) => {
        performance.clearMeasures('price-highlight')
        el.addEventListener(
          'click',
          (event) => {
            const start = event.timeStamp
            const check = () => {
              const polygon = document.querySelector(
                '.evidence polygon[data-active=true][aria-label="Цена на странице 1"]',
              )
              if (!polygon || !polygon.getBoundingClientRect().width) {
                requestAnimationFrame(check)
                return
              }
              // Sample after a full paint opportunity, excluding browser-driver dispatch.
              requestAnimationFrame(() => {
                performance.measure('price-highlight', { start, end: performance.now() })
              })
            }
            requestAnimationFrame(check)
          },
          { capture: true, once: true },
        )
      })
      await price.click()
      await expect(active).toHaveAttribute('aria-label', 'Цена на странице 1')
      await expect(active).toBeInViewport()
      const elapsed = await page.waitForFunction(
        () => performance.getEntriesByName('price-highlight')[0]?.duration ?? 0,
        {},
        { timeout: 5000 },
      )
      samples.push(Math.round((await elapsed.jsonValue()) * 10) / 10)
      await elapsed.dispose()
    }
    const ordered = samples.slice(6).sort((a, b) => a - b)
    const result = {
      browser: browser.version(),
      viewport: page.viewportSize(),
      cold: samples[0],
      warmups: 5,
      count: ordered.length,
      p50: ordered[14],
      p95: ordered[28],
      max: ordered[29],
      samples_ms: samples,
    }
    const dir = resolve('../var/release')
    await mkdir(dir, { recursive: true })
    await writeFile(resolve(dir, 'highlight.json'), JSON.stringify(result, null, 2) + '\n')
    expect(samples).toHaveLength(36)
    expect(samples.every((v) => Number.isFinite(v) && v > 0)).toBe(true)
  })
})
