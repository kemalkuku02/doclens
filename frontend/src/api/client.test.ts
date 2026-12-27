import { it, expect, vi } from 'vitest'
import { ApiClient } from './client'
import { money } from '../app/format'
it('передаёт ту же версию и ключ после обрыва', async () => {
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ csrf: 'csrf' }))
    .mockRejectedValueOnce(new TypeError())
    .mockResolvedValueOnce(Response.json({ revision: 2 }))
  vi.stubGlobal('fetch', fetch)
  const client = new ApiClient()
  await client.me()
  await client.commitOrder({
    preview_id: 'test',
    revision: 1,
    mode: 'two_way',
    payment_basis: 'unknown',
  })
  const [a, b] = fetch.mock.calls.slice(1).map((call) => call[1].headers as Headers)
  expect(a?.get('X-CSRF-Token')).toBe('csrf')
  expect(a?.get('If-Match')).toBe('"1"')
  expect(a?.get('Idempotency-Key')).toBeTruthy()
  expect(a?.get('Idempotency-Key')).toEqual(b?.get('Idempotency-Key'))
})
it('показывает точную сумму без округления и отличает незаполненное поле', () => {
  expect(money('123456789012345678.90', true)).toBe('+123 456 789 012 345 678,90 ₽')
  expect(money('0.00', true)).toBe('0,00 ₽')
  expect(money(null)).toBe('—')
  expect(money('-5.01')).toBe('−5,01 ₽')
})
