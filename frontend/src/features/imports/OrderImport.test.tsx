import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, it, expect, vi } from 'vitest'
import { OrderImport } from './OrderImport'
import { api, ApiError } from '../../api/client'

const order = {
  preview_id: 'test',
  proposed_version: 1,
  revision: 0,
  previous: null,
  number: '0037',
  date: '2026-03-16',
  expires_at: '2026-03-16T18:00:00Z',
  supplier_id: 'Z002',
  supplier_inn: '0123400000',
  supplier_name: 'ООО «Меридиан»',
  row_count: 1,
  currency: 'RUB',
  total: '1250.00',
  vat_included: false,
  lines: [
    {
      sku: 'A-1',
      name: 'Кабель',
      price: '625.00',
      unit: 'шт',
      qty: 2,
      line_total: '1250.00',
      source_row: 2,
    },
  ],
}
function prepare() {
  const user = userEvent.setup()
  const done = vi.fn()
  render(<OrderImport onClose={() => {}} onComplete={done} />)
  const upload = () =>
    user.upload(
      screen.getByLabelText('Выбрать файл заказа'),
      new File(['test'], 'заказ.xlsx', {
        type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      }),
    )
  return { user, done, upload }
}

describe('Импорт заказа', () => {
  it('test_preview_before_commit', async () => {
    vi.spyOn(api, 'previewOrder').mockResolvedValue(order)
    const commit = vi.spyOn(api, 'commitOrder').mockImplementation(() => new Promise(() => {}))
    const { user, upload } = prepare()
    await upload()
    expect(await screen.findByText('ООО «Меридиан»')).toBeVisible()
    expect(screen.getByText('Кабель')).toBeVisible()
    expect(commit).not.toHaveBeenCalled()
    const button = screen.getByRole('button', { name: 'Подтвердить импорт' })
    await user.dblClick(button)
    expect(commit).toHaveBeenCalledTimes(1)
    expect(button).toBeDisabled()
    expect(commit.mock.calls[0]?.[0]).toMatchObject({ preview_id: 'test', mode: 'two_way' })
  })
  it('показывает место ошибки вместе со ссылкой на шаблон', async () => {
    vi.spyOn(api, 'previewOrder').mockRejectedValue(
      new ApiError(422, {
        code: 'INVALID_CELL',
        message: 'Укажите номер заказа',
        details: { cell: 'D2' },
      }),
    )
    const { upload } = prepare()
    await upload()
    expect(await screen.findByRole('alert')).toHaveTextContent('D2')
    expect(screen.getByRole('link', { name: /Скачать шаблон/ })).toHaveAttribute(
      'href',
      '/api/v1/imports/orders/template',
    )
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: 'Подтвердить импорт' })).not.toBeInTheDocument(),
    )
  })
})

it('склад требует явного выбора и оплаты по факту приёмки', async () => {
  vi.spyOn(api, 'previewOrder').mockResolvedValue(order)
  const commit = vi.spyOn(api, 'commitOrder').mockImplementation(() => new Promise(() => {}))
  const { user, upload } = prepare()
  await upload()
  const mode = await screen.findByLabelText('Режим сверки')
  expect(mode).toHaveValue('two_way')
  await user.selectOptions(mode, 'three_way')
  const save = screen.getByRole('button', { name: 'Подтвердить импорт' })
  expect(save).toBeDisabled()
  await user.selectOptions(screen.getByLabelText('Условие оплаты'), 'prepaid')
  expect(save).toBeDisabled()
  expect(screen.getByText(/по факту приёмки/i, { selector: 'p' })).toBeVisible()
  await user.selectOptions(screen.getByLabelText('Условие оплаты'), 'on_receipt')
  await user.click(save)
  expect(commit.mock.calls[0]?.[0]).toMatchObject({ mode: 'three_way', payment_basis: 'on_receipt' })
})
