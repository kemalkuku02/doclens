import type { Page } from '@playwright/test'
import { describe, expect, it, vi } from 'vitest'

const spawn = vi.hoisted(() => vi.fn())
vi.mock('node:child_process', () => ({ spawnSync: spawn }))
vi.mock('@playwright/test', () => ({}))
import { withStack } from '../../e2e/stack'

describe('Частичный запуск браузерного профиля', () => {
  it('пробует убрать только свой профиль после таймаута и сохраняет исходную ошибку', async () => {
    const timeout = Object.assign(new Error('setup timed out'), { code: 'ETIMEDOUT' })
    spawn.mockReturnValueOnce({ error: timeout }).mockReturnValueOnce({ status: 0, stdout: '' })
    const run = vi.fn()
    await expect(withStack({} as Page, 'C', run)).rejects.toBe(timeout)
    expect(run).not.toHaveBeenCalled()
    expect(spawn).toHaveBeenCalledTimes(2)
    const [, args] = spawn.mock.calls[0]!
    expect(args[2]).toMatch(/^[a-f0-9]{12}$/)
    expect(spawn.mock.calls[1]?.[1]).toEqual(['scripts/e2e.py', 'stop', args[2]])
  })
})
