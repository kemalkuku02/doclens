import AxeBuilder from '@axe-core/playwright'
import { expect, type Page } from '@playwright/test'
export async function audit(page: Page, state: string) {
  const result = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
    .analyze()
  const failures = result.violations.map((v) => [
    v.id,
    v.nodes.slice(0, 3).map((n) => [n.target.join(' '), n.failureSummary]),
  ])
  expect.soft(failures, state).toEqual([])
}
