import { it, expect, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { render, screen } from '@testing-library/react'
import { MemoryRouter, Routes, Route } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { api } from '../../api/client'
import { documentView } from '../../test/review'
import { History } from './History'

it('история сравнивает значения снимков и открывает выбранную проверку', async () => {
  const user = userEvent.setup()
  const event = {
    created_at: '2026-03-10T12:53:00Z',
    before_ref: null,
    login: 'operator',
    reason: null,
    details: {},
  }
  vi.spyOn(api, 'history').mockResolvedValue({
    items: [
      {
        ...event,
        id: 'e3',
        command: 'correct_field',
        before_ref: 'c1',
        after_ref: 'c2',
        reason: 'По оригиналу',
        details: { path: 'invoice.lines.0.price', previous_value: '5700.00', value: '5200.00' },
      },
      { ...event, id: 'e2', command: 'extracted', after_ref: 'c1' },
      { ...event, id: 'e1', command: 'invoice.received', after_ref: 'file' },
    ],
  })
  const changed = documentView()
  changed.fields[0]!.effective_value = '5200.00'
  changed.revision = 5
  vi.spyOn(api, 'getCheck').mockImplementation(async (id) => (id === 'c2' ? changed : documentView()))
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={['/invoices/id/history']}>
        <Routes>
          <Route path="/invoices/:id/history" element={<History />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  expect(await screen.findByText('Счёт загружен')).toBeVisible()
  expect(screen.getAllByRole('link', { name: 'Открыть снимок' })).toHaveLength(2)
  expect(screen.getAllByRole('link', { name: 'Открыть снимок' })[0]).toHaveAttribute(
    'href',
    '/checks/c2',
  )
  await user.click(screen.getByRole('button', { name: 'Сравнить с предыдущей' }))
  const dialog = await screen.findByRole('dialog')
  expect(await screen.findByRole('cell', { name: /5\s200,00/ })).toBeVisible()
  expect(dialog).toHaveTextContent(/5\s700,00/)
  expect(dialog).toHaveTextContent('Строка 1 · Цена')
})
