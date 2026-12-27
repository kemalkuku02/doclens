import { it, expect, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { act, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { api, ApiError } from '../api/client'
import { App } from './App'

const actor = { profile: 'local' as const, id: 'op', login: 'operator', csrf: 'csrf', role: 'operator' }
it('вход с клавиатуры открывает пустую очередь со стартовыми действиями', async () => {
  vi.spyOn(api, 'profile').mockResolvedValue({ profile: 'local' })
  vi.spyOn(api, 'me').mockRejectedValue(
    new ApiError(401, { code: 'SESSION_REQUIRED', message: 'Войдите' }),
  )
  const login = vi.spyOn(api, 'login').mockResolvedValue(actor)
  vi.spyOn(api, 'invoices').mockResolvedValue({ items: [], next_cursor: null })
  const user = userEvent.setup()
  render(
    <MemoryRouter initialEntries={['/inbox']}>
      <App />
    </MemoryRouter>,
  )
  const input = await screen.findByLabelText('Одноразовый код')
  await user.tab()
  expect(input).toHaveFocus()
  await user.keyboard('code123{Enter}')
  expect(login).toHaveBeenCalledWith('code123')
  expect(await screen.findByText('Здесь появятся счета')).toBeVisible()
  expect(screen.getByRole('button', { name: 'Загрузить счета' })).toBeEnabled()
  expect(screen.getByRole('button', { name: 'Импортировать заказ' })).toBeEnabled()
})
it('в демо нет поля пароля и нет запроса с данными оператора', async () => {
  const profile = { profile: 'demo' as const, has_session: false }
  vi.spyOn(api, 'profile').mockResolvedValue(profile)
  vi.spyOn(api, 'me').mockRejectedValue(
    new ApiError(401, { code: 'SESSION_REQUIRED', message: 'Войдите' }),
  )
  const login = vi.spyOn(api, 'login').mockResolvedValue({ ...actor, ...profile })
  vi.spyOn(api, 'invoices').mockResolvedValue({ items: [], next_cursor: null })
  render(
    <MemoryRouter initialEntries={['/inbox']}>
      <App />
    </MemoryRouter>,
  )
  expect(await screen.findByText('Здесь появятся счета')).toBeVisible()
  expect(api.me).not.toHaveBeenCalled()
  expect(login).toHaveBeenCalledOnce()
  expect(login).toHaveBeenCalledWith()
  expect(screen.getByText('Деморежим')).toBeVisible()
})

it('при истечении сессии очищает данные предыдущего оператора', async () => {
  vi.spyOn(api, 'profile').mockResolvedValue({ profile: 'local' })
  vi.spyOn(api, 'me').mockResolvedValue(actor)
  vi.spyOn(api, 'invoices').mockResolvedValue({ items: [], next_cursor: null })
  render(
    <MemoryRouter initialEntries={['/inbox']}>
      <App />
    </MemoryRouter>,
  )
  expect(await screen.findByText('Здесь появятся счета')).toBeVisible()
  act(() => {
    window.dispatchEvent(new Event('doclens:expired'))
  })
  expect(await screen.findByLabelText('Одноразовый код')).toBeVisible()
  expect(screen.queryByText('Здесь появятся счета')).toBeNull()
})

it('учебный комплект открывает предпросмотр без автоматической записи', async () => {
  const profile = { profile: 'demo' as const, has_session: false }
  vi.spyOn(api, 'profile').mockResolvedValue(profile)
  vi.spyOn(api, 'login').mockResolvedValue({ ...actor, ...profile })
  vi.spyOn(api, 'invoices').mockResolvedValue({ items: [], next_cursor: null })
  vi.spyOn(api, 'example').mockResolvedValue(new File(['file'], 'order.xlsx'))
  const preview = vi
    .spyOn(api, 'previewOrder')
    .mockRejectedValue(new ApiError(422, { code: 'SHEET', message: 'Проверьте ячейку' }))
  const commit = vi.spyOn(api, 'commitOrder')
  render(
    <MemoryRouter initialEntries={['/inbox']}>
      <App />
    </MemoryRouter>,
  )
  await userEvent.click(await screen.findByRole('button', { name: 'Открыть учебный пример' }))
  expect(await screen.findByText('Проверьте ячейку')).toBeVisible()
  expect(preview).toHaveBeenCalledOnce()
  expect(commit).not.toHaveBeenCalled()
})
