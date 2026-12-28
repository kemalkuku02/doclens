import { it, expect, vi } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { api, type Types } from '../../api/client'
import { JobProgress } from './BatchUpload'

function example(): Types['Job'] {
  return {
    id: 'active',
    invoice_id: 'inv',
    revision: 1,
    attempt: 1,
    status: 'processing',
    page_no: 1,
    page_count: 4,
    created_at: '2026-03-10T12:53:00Z',
    next_at: '2026-03-10T12:53:00Z',
    error_code: null,
    cancel_requested: false,
    allowed_actions: ['cancel'],
  }
}
it('показывает прогресс, отменяет и следит за новой попыткой', async () => {
  const current = example()
  const cancelled: Types['Job'] = {
    ...current,
    status: 'cancelled',
    cancel_requested: true,
    allowed_actions: ['retry'],
  }
  const queued: Types['Job'] = {
    ...current,
    id: 'second',
    attempt: 0,
    revision: 2,
    status: 'queued',
    page_no: 0,
  }
  const job = vi
    .spyOn(api, 'job')
    .mockResolvedValueOnce(current)
    .mockResolvedValue({ ...queued, status: 'ready', page_no: 4, allowed_actions: [] })
  const change = vi
    .spyOn(api, 'jobAction')
    .mockResolvedValueOnce(cancelled)
    .mockResolvedValueOnce(queued)
  const user = userEvent.setup()
  const cache = new QueryClient()
  render(
    <QueryClientProvider client={cache}>
      <JobProgress id="active" />
    </QueryClientProvider>,
  )
  expect(await screen.findByRole('progressbar')).toHaveAttribute('value', '1')
  await user.click(screen.getByRole('button', { name: 'Отменить обработку' }))
  expect(change).toHaveBeenCalledWith(current, 'cancel')
  await user.click(await screen.findByRole('button', { name: 'Повторить обработку' }))
  expect(change).toHaveBeenCalledWith(cancelled, 'retry')
  expect(await screen.findByText('Готово')).toBeVisible()
  expect(job).toHaveBeenLastCalledWith('second', expect.any(AbortSignal))
  await waitFor(() => expect(screen.queryByRole('button')).toBeNull())
})
it('повторно открытый готовый результат не опрашивает сервер', () => {
  const job = vi.spyOn(api, 'job')
  const cache = new QueryClient()
  render(
    <QueryClientProvider client={cache}>
      <JobProgress id="done" ready />
    </QueryClientProvider>,
  )
  expect(screen.getByText('Готово')).toBeVisible()
  expect(job).not.toHaveBeenCalled()
})
