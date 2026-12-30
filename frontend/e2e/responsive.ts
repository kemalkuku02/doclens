import { writeFile, mkdir } from 'node:fs/promises'
import { resolve } from 'node:path'
import { expect, type Page } from '@playwright/test'
const sessions = new WeakMap<Page, import('@playwright/test').CDPSession>()
export async function size(page: Page, width: number, height: number, zoom: number) {
  // Chrome page zoom divides the CSS layout viewport and changes devicePixelRatio.
  let cdp = sessions.get(page)
  if (!cdp) {
    cdp = await page.context().newCDPSession(page)
    sessions.set(page, cdp)
  }
  await page.setViewportSize({ width: Math.floor(width / zoom), height: Math.floor(height / zoom) })
  await cdp.send('Emulation.setDeviceMetricsOverride', {
    width: Math.floor(width / zoom),
    height: Math.floor(height / zoom),
    deviceScaleFactor: zoom,
    mobile: false,
  })
  await page.evaluate(async () => {
    window.scrollTo(0, 0)
    await document.fonts.ready
    await new Promise<void>((r) => requestAnimationFrame(() => requestAnimationFrame(() => r())))
  })
}
export async function responsiveProof(page: Page, name: string, expectedWidth: number) {
  // Capture through the same CDP session. A fullPage capture via a different session
  // can restore the default viewport while painting a narrow layout.
  const cdp = sessions.get(page)!
  const { cssContentSize, cssLayoutViewport } = await cdp.send('Page.getLayoutMetrics')
  const { data } = await cdp.send('Page.captureScreenshot', {
    format: 'png',
    captureBeyondViewport: true,
    fromSurface: true,
    clip: { x: 0, y: 0, width: cssLayoutViewport.clientWidth, height: cssContentSize.height, scale: 1 },
  })
  const png = Buffer.from(data, 'base64')
  expect(png.readUInt32BE(16)).toBe(expectedWidth)
  const dir = resolve('..', 'var/evidence/browser')
  await mkdir(dir, { recursive: true })
  await writeFile(resolve(dir, name + '.png'), png)
}
export async function fits(page: Page, state: string) {
  const broken = await page.evaluate(() => {
    const problems: string[] = []
    const root = document.documentElement
    if (root.scrollWidth > root.clientWidth + 1)
      problems.push('страница ' + root.scrollWidth + ' / ' + root.clientWidth)
    for (const node of document.querySelectorAll<HTMLElement>(
      '.comparison strong,.read-value strong,.review-sum strong,.review-total strong,.decision-amount,.modal,.field-actions button,.review-actions,.shell-inner,.review-title,.finding-panel,.order-strip,.position-toolbar,.modal-actions,.modal-title,.toast,.audit-list,.review-id,.allocation-panel,.allocation-head,.allocation-facts,.alloc-lot,.allocation-actions,.decision-stock,.lot-movement,.decision-conflict,.extra-filters,.extra-filters .control',
    )) {
      if (!node.clientWidth) continue
      const box = node.getBoundingClientRect()
      if (node.scrollWidth > node.clientWidth + 1 || box.x < -1 || box.right > root.clientWidth + 1)
        problems.push(
          (node.className || node.innerText.slice(0, 30)) +
            ' ' +
            node.scrollWidth +
            '/' +
            node.clientWidth +
            ' x=' +
            Math.round(box.x),
        )
    }
    return problems
  })
  expect.soft(broken, state).toEqual([])
}
