import { it, expect, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Routes, Route } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { api, ApiError } from '../../api/client'
import { WorkspaceContext } from '../../app/context'
import { documentView } from '../../test/review'
import { Review } from './Review'
import { rotatePoint } from '../../components/PageCanvas'

function launch(view = documentView(), cached?: ReturnType<typeof documentView>) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 15000 } } })
  if (cached) client.setQueryData(['invoice', 'bill-id'], cached)
  const notify = vi.fn()
  vi.spyOn(api, 'getInvoice').mockResolvedValue(view)
  render(
    <QueryClientProvider client={client}>
      <WorkspaceContext.Provider
        value={{
          actor: { id: 'a', login: 'test', profile: 'test', csrf: 'test', role: 'operator' },
          notify,
          importOrder: vi.fn(),
        }}
      >
        <MemoryRouter initialEntries={['/invoices/bill-id']}>
          <Routes>
            <Route path="/invoices/:id" element={<Review />} />
          </Routes>
        </MemoryRouter>
      </WorkspaceContext.Provider>
    </QueryClientProvider>,
  )
  return { user: userEvent.setup(), notify }
}
it('test_confirm_preserves_difference', async () => {
  const changed = documentView()
  changed.fields[0]!.verification = 'confirmed'
  changed.revision = 5
  const confirm = vi.spyOn(api, 'confirm').mockResolvedValue(changed)
  const { user, notify } = launch()
  expect(await screen.findByAltText('Оригинал, страница 2')).toHaveAttribute(
    'src',
    '/api/v1/invoices/bill-id/versions/pdf/pages/2',
  )
  const box = await screen.findByRole('button', { name: 'Цена на странице 2' })
  const initial = box.getAttribute('points')
  expect(initial).toContain('0.63,0.43')
  await user.click(screen.getByRole('button', { name: 'Увеличить' }))
  expect(box.getAttribute('points')).toBe(initial)
  await user.click(screen.getByRole('button', { name: 'Предыдущая страница' }))
  expect(screen.getByAltText('Оригинал, страница 1')).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Артикул на странице 1' }))
  expect(screen.getByRole('heading', { name: 'Артикул' })).toHaveFocus()
  await user.click(screen.getByRole('button', { name: /^5\s700,00\s₽ · Цена по счёту, строка 1$/ }))
  expect(screen.getByAltText('Оригинал, страница 2')).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Цифра прочитана верно' }))
  await waitFor(() =>
    expect(notify).toHaveBeenCalledWith(expect.stringContaining('ещё не согласовано')),
  )
  expect(confirm).toHaveBeenCalledOnce()
  expect(screen.getAllByText(/\+5\s000,00\s₽/).length).toBeGreaterThan(0)
  expect(screen.getByText('Ожидает решения')).toBeVisible()
  expect(screen.getByText('Прочтение подтверждено')).toBeVisible()
})
it('сохраняет правку с основанием и показывает историю', async () => {
  const after = documentView()
  Object.assign(after.fields[0]!, {
    effective_value: '5200.00',
    verification: 'corrected',
    review: {
      reason: 'По оригиналу',
      actor: 'Анна',
      at: '2026-03-10T12:53:00Z',
      previous_value: '5700.00',
      origin: 'source',
    },
  })
  after.revision++
  after.check!.findings = []
  after.check!.check_status = 'matched'
  const save = vi.spyOn(api, 'correct').mockResolvedValue(after)
  const { user } = launch()
  await user.click(await screen.findByRole('button', { name: 'Исправить' }))
  const input = screen.getByLabelText('Новое значение')
  await user.clear(input)
  await user.type(input, '5 200,00')
  await user.type(screen.getByLabelText('Основание'), 'По оригиналу')
  await user.click(screen.getByRole('button', { name: 'Сохранить исправление' }))
  expect(save).toHaveBeenCalledWith(
    expect.objectContaining({ revision: 4 }),
    'price',
    expect.objectContaining({ value: '5200.00', reason: 'По оригиналу' }),
  )
  expect(await screen.findByText(/Анна.*По оригиналу/)).toBeVisible()
  expect(screen.getByRole('link', { name: 'История' })).toHaveAttribute(
    'href',
    '/invoices/bill-id/history',
  )
})
it('при конфликте оставляет черновик и требует обновления', async () => {
  vi.spyOn(api, 'correct').mockRejectedValue(
    new ApiError(409, { code: 'VERSION_CONFLICT', message: 'Версия изменилась' }),
  )
  const { user } = launch()
  await user.click(await screen.findByRole('button', { name: 'Исправить' }))
  const input = screen.getByLabelText('Новое значение')
  await user.clear(input)
  await user.type(input, '123,45')
  await user.type(screen.getByLabelText('Основание'), 'Сверено')
  await user.click(screen.getByRole('button', { name: 'Сохранить исправление' }))
  expect(await screen.findByText('Есть новая версия')).toBeVisible()
  expect(input).toHaveValue('123,45')
  expect(screen.getByRole('button', { name: 'Сохранить исправление' })).toBeDisabled()
})
it('привязка поворачивается вместе с видимой страницей', () => {
  expect(rotatePoint([0.2, 0.25], 90)).toEqual([0.75, 0.2])
  expect(rotatePoint([0.2, 0.25], 180)).toEqual([0.8, 0.75])
  expect(rotatePoint([0.2, 0.25], 270)).toEqual([0.25, 0.8])
})

it('видно что фильтр скрыл спорную позицию, можно снять фильтр', async () => {
  const { user } = launch()
  await user.type(await screen.findByRole('searchbox', { name: 'Найти позицию' }), 'другое')
  expect(screen.queryByRole('button', { name: /^5\s700,00\s₽ · Цена по счёту, строка 1$/ })).toBeNull()
  await user.click(screen.getByRole('button', { name: 'Скрыто спорных строк — 1. Показать все' }))
  expect(screen.getByRole('button', { name: /^5\s700,00\s₽ · Цена по счёту, строка 1$/ })).toBeVisible()
})
it('требует явного повторного сохранения после сравнения с новой версией', async () => {
  const latest = documentView()
  latest.revision = 7
  latest.fields[0]!.effective_value = '5300.00'
  const correct = vi
    .spyOn(api, 'correct')
    .mockRejectedValueOnce(
      new ApiError(409, { code: 'VERSION_CONFLICT', message: 'Версия изменилась' }),
    )
    .mockResolvedValue({ ...latest, revision: 8 })
  const { user } = launch()
  await user.click(await screen.findByRole('button', { name: 'Исправить' }))
  vi.mocked(api.getInvoice).mockResolvedValue(latest)
  const input = screen.getByLabelText('Новое значение')
  await user.clear(input)
  await user.type(input, '5200')
  await user.type(screen.getByLabelText('Основание'), 'Оригинал')
  await user.click(screen.getByRole('button', { name: 'Сохранить исправление' }))
  await user.click(await screen.findByRole('button', { name: 'Перечитать и сравнить' }))
  expect(await screen.findByText(/Сейчас в счёте 5\s300,00/)).toBeVisible()
  expect(correct).toHaveBeenCalledTimes(1)
  expect(input).toHaveValue('5200')
  await user.click(screen.getByRole('button', { name: 'Сохранить исправление' }))
  expect(correct).toHaveBeenLastCalledWith(
    expect.objectContaining({ revision: 7 }),
    'price',
    expect.objectContaining({ value: '5200.00' }),
  )
})

it('при сбое перечтения защита старого черновика сохраняется', async () => {
  vi.spyOn(api, 'correct').mockRejectedValue(
    new ApiError(409, { code: 'VERSION_CONFLICT', message: 'Версия изменилась' }),
  )
  const { user } = launch()
  await user.click(await screen.findByRole('button', { name: 'Исправить' }))
  vi.mocked(api.getInvoice).mockRejectedValue(new Error('offline'))
  const input = screen.getByLabelText('Новое значение')
  await user.clear(input)
  await user.type(input, '123')
  await user.type(screen.getByLabelText('Основание'), 'Сверено')
  await user.click(screen.getByRole('button', { name: 'Сохранить исправление' }))
  await user.click(await screen.findByRole('button', { name: 'Перечитать и сравнить' }))
  expect(await screen.findByText(/Сервис недоступен/)).toBeVisible()
  expect(screen.getByRole('button', { name: 'Сохранить исправление' })).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Перечитать и сравнить' })).toBeEnabled()
})

it('объясняет восстановление OCR и сохраняет оригинал при отсутствии весов', async () => {
  launch({
    ...documentView(),
    processing_status: 'failed',
    error_code: 'MODEL_UNAVAILABLE',
    check: null,
  })
  const reason = await screen.findByRole('alert')
  expect(reason).toHaveTextContent(/веса OCR/i)
  expect(reason).toHaveTextContent('python scripts/prepare_models.py')
  expect(screen.getByRole('link', { name: 'Скачать оригинал' })).toBeVisible()
})

it('показывает оба источника при конфликте текста и OCR', async () => {
  const data = documentView()
  Object.assign(data.fields[0]!, {
    status: 'uncertain',
    alternatives: ['5 200,00'],
    reasons: ['SOURCE_CONFLICT'],
  })
  const { user } = launch(data)
  await user.click(await screen.findByText('Как прочитано поле'))
  expect(screen.getByText(/Текст PDF и распознавание изображения расходятся/)).toBeVisible()
  expect(screen.getByText(/Другие варианты — 5 200,00/)).toBeVisible()
})

it('обе части названия ведут на нужную страницу, выбор внутри оригинала сохраняет страницу', async () => {
  const data = documentView()
  const value = data.fields[0]!
  value.evidence.unshift({ ...value.evidence[0]!, page_no: 1 })
  const { user } = launch(data)
  await user.click(await screen.findByRole('button', { name: 'На странице 2' }))
  expect(screen.getByAltText('Оригинал, страница 2')).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Цена на странице 2' }))
  expect(screen.getByAltText('Оригинал, страница 2')).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'На странице 1' }))
  expect(screen.getByAltText('Оригинал, страница 1')).toBeVisible()
})

it('не разрешает подтверждать неразобранную часть как обычную цифру', async () => {
  const data = documentView()
  Object.assign(data.fields[0]!, {
    field_type: 'fragment',
    status: 'uncertain',
    raw_text: 'Неизвестный товар',
    effective_value: null,
    normalized_value: null,
  })
  Object.assign(data.check!.findings[0]!, {
    code: 'OCR_UNCERTAIN',
    blocking: true,
    explanation: 'Не установлена граница строки',
  })
  launch(data)
  expect(await screen.findByRole('heading', { name: 'Фрагмент таблицы' })).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Исправить' })).toBeNull()
  expect(screen.getByText('Неизвестный товар')).toBeVisible()
  expect(screen.getByText(/исправленную версию счёта/)).toBeVisible()
})

it('дубли сравнивает по реквизитам, смена версии требует основания', async () => {
  const view = documentView()
  const issue = view.check!.findings[0]!
  Object.assign(issue, {
    code: 'POSSIBLE_DUPLICATE',
    blocking: true,
    explanation: 'Возможно, этот счёт уже зарегистрирован',
  })
  Object.assign(view, {
    edition: 1,
    duplicates: [
      {
        invoice_id: 'old',
        document_version_id: 'old-doc',
        filename: 'previous.pdf',
        number: '105',
        date: '2026-03-10',
        currency: 'RUB',
        total: '52000.00',
        supplier_name: 'ООО Меридиан',
        supplier_inn: '0000000000',
        edition: 1,
        revision: 7,
        reasons: ['inn'],
        decision_status: 'pending',
      },
    ],
  })
  view.allowed_actions.push('resolve_duplicate')
  const decide = vi.spyOn(api, 'resolveDuplicate').mockResolvedValue(documentView())
  const { user } = launch(view)
  await user.click(await screen.findByRole('button', { name: 'Сравнить версии' }))
  expect(screen.getByText('previous.pdf')).toBeVisible()
  await user.click(screen.getByRole('radio', { name: /Заменить/ }))
  const save = screen.getByRole('button', { name: 'Сохранить выбор' })
  expect(save).toBeDisabled()
  await user.type(screen.getByLabelText('Основание'), 'Подтверждена новая редакция')
  expect(save).toBeDisabled()
  await user.click(screen.getByRole('checkbox', { name: /Сверено/ }))
  await user.click(save)
  expect(decide).toHaveBeenCalledWith(view, {
    action: 'replace',
    other_invoice_id: 'old',
    other_revision: 7,
    reason: 'Подтверждена новая редакция',
    confirmed: true,
  })
})

it('ручная связь привязана к показанной строке и версии заказа', async () => {
  const view = documentView()
  Object.assign(view.check!.findings[0]!, { code: 'SKU_AMBIGUOUS', blocking: true, field_id: 'sku' })
  view.check!.pairs = []
  view.allowed_actions.push('link_line')
  const link = vi.spyOn(api, 'linkLine').mockResolvedValue(documentView())
  const { user } = launch(view)
  await user.click(await screen.findByRole('button', { name: 'Сопоставить вручную' }))
  await user.click(screen.getByRole('radio', { name: /P-01/ }))
  await user.type(screen.getByLabelText('Основание'), 'По спецификации')
  await user.click(screen.getByRole('checkbox', { name: /Сверено/ }))
  await user.click(screen.getByRole('button', { name: 'Сохранить выбор' }))
  expect(link).toHaveBeenCalledWith(view, 'row', {
    order_version_id: 'version-id',
    order_line_id: 'ordered',
    reason: 'По спецификации',
    confirmed: true,
  })
})

it('основание исключения вводится вручную, Enter не согласует счёт', async () => {
  const view = documentView()
  view.allowed_actions.push('dispute', 'accept_with_reason', 'draft')
  const decide = vi.spyOn(api, 'decide').mockResolvedValue(view)
  const { user } = launch(view)
  await user.click(await screen.findByRole('button', { name: 'Принять решение' }))
  expect(screen.getByText('Склад не проверялся')).toBeVisible()
  const submit = screen.getByRole('button', { name: 'Подтвердить согласование' })
  const input = screen.getByLabelText('Основание по вопросу 1')
  expect(input).toHaveValue('')
  expect(submit).toBeDisabled()
  await user.type(input, '{Enter}По заявке 42-А')
  expect(decide).not.toHaveBeenCalled()
  await user.click(submit)
  expect(decide).toHaveBeenCalledWith(view, {
    decision: 'accepted',
    check_id: 'saved',
    reason_by_finding: { mismatch: 'По заявке 42-А' },
  })
})
it('спор требует отдельного основания и сохраняет текст при конфликте версий', async () => {
  const view = documentView()
  view.allowed_actions.push('dispute')
  const decide = vi
    .spyOn(api, 'decide')
    .mockRejectedValue(new ApiError(409, { code: 'VERSION_CONFLICT', message: 'Версия изменилась' }))
  const { user } = launch(view)
  await user.click(await screen.findByRole('button', { name: 'Оспорить счёт' }))
  expect(screen.queryByRole('button', { name: 'Подтвердить согласование' })).toBeNull()
  const submit = screen.getByRole('button', { name: 'Подтвердить спор' })
  expect(submit).toBeDisabled()
  await user.type(screen.getByLabelText('Причина спора'), 'Условия не согласованы')
  await user.click(submit)
  expect(await screen.findByText('Есть новая версия')).toBeVisible()
  expect(screen.getByLabelText('Причина спора')).toHaveValue('Условия не согласованы')
  expect(submit).toBeDisabled()
  expect(decide).toHaveBeenCalledOnce()
})

it('задаёт область клавишами после поворота и возвращает фокус без отправки формы', async () => {
  const update = vi.spyOn(api, 'correct').mockResolvedValue(documentView())
  const { user } = launch()
  await user.click(await screen.findByRole('button', { name: 'Исправить' }))
  await user.click(screen.getByRole('button', { name: 'Указать область на странице' }))
  const dialog = screen.getByRole('dialog')
  const rotate = dialog.querySelector<HTMLButtonElement>('[aria-label="Повернуть"]')!
  await user.click(rotate)
  const region = dialog.querySelector<HTMLElement>('.page-scroll')!
  region.focus()
  await user.keyboard('{ArrowRight}{Shift>}{ArrowDown}{/Shift}{Enter}')
  expect(screen.getByText('Выделено вручную · страница 2')).toBeVisible()
  expect(screen.getByRole('button', { name: 'Изменить область' })).toHaveFocus()
  expect(update).not.toHaveBeenCalled()
  await user.clear(screen.getByLabelText('Новое значение'))
  await user.type(screen.getByLabelText('Новое значение'), '5200,00')
  await user.type(screen.getByLabelText('Основание'), 'Другая строка')
  await user.click(screen.getByRole('button', { name: 'Сохранить исправление' }))
  await waitFor(() => expect(update).toHaveBeenCalledOnce())
  const selected = update.mock.calls[0]![2].evidence!
  expect(selected.page_no).toBe(2)
  expect(selected.bbox.map((x) => Math.round(x * 100))).toEqual([63, 42, 78, 47])
})

it('Tab ведёт на выбранную область, стрелки и Home переходят между полями', async () => {
  const data = documentView()
  data.fields[1]!.evidence[0]!.page_no = 2
  const { user } = launch(data)
  const price = await screen.findByRole('button', { name: 'Цена на странице 2' })
  const sku = screen.getByRole('button', { name: 'Артикул на странице 2' })
  expect(sku).toHaveAttribute('tabindex', '-1')
  screen.getByRole('region', { name: 'Область страницы' }).focus()
  await user.tab()
  expect(price).toHaveFocus()
  await user.keyboard('{ArrowDown}')
  expect(sku).toHaveFocus()
  await user.keyboard('{Home}')
  expect(price).toHaveFocus()
  await user.keyboard('{End}{Enter}')
  expect(screen.getByRole('heading', { name: 'Артикул' })).toHaveFocus()
})

it('объясняет обязательную сверку цены по растру при высокой оценке движка', async () => {
  const data = documentView()
  Object.assign(data.fields[0]!, {
    engine: 'ocr',
    status: 'uncertain',
    confidence: 0.995,
    evidence: data.fields[0]!.evidence.map((e) => ({ ...e, engine: 'ocr' })),
    reasons: ['RASTER_REVIEW_REQUIRED'],
  })
  Object.assign(data.check!.findings[0]!, { code: 'OCR_UNCERTAIN', blocking: true })
  const { user } = launch(data)
  expect(await screen.findByText(/Цифры со скана или фото нужно сверить/)).toBeVisible()
  expect(screen.getByText(/Рамка OCR может включать подпись или всю строку/)).toBeVisible()
  await user.click(screen.getByText('Как прочитано поле'))
  expect(screen.getByText(/Обязательная проверка по оригиналу/)).toBeVisible()
  expect(screen.queryByText('RASTER_REVIEW_REQUIRED')).toBeNull()
})

function withReceipts() {
  const view = documentView()
  const check = view.check!
  const order = view.order!
  order.mode = check.mode = 'three_way'
  order.payment_basis = 'on_receipt'
  order.ledger_revision = view.current_ledger_revision = 7
  check.input_versions = {
    ledger_revision: 7,
    document: 'pdf',
    order: 'version-id',
    invoice_revision: view.revision,
  }
  view.inventory = {
    ledger_revision: 7,
    receipts: [
      {
        receipt_id: 'r1',
        receipt_number: 'GR-57',
        time_precision: 'instant',
        source_timezone: '+05:30',
        received_at: '2026-03-09T19:35:00.001034+00:00',
        posted_at: check.as_of,
        receipt_date: '2026-03-10',
        source_version_id: 's1',
        source_hash: 'hash',
        ledger_revision: 7,
        lines: [{ receipt_line_id: 'lot', order_line_id: 'ordered', qty: 10, source_row: 12 }],
      },
    ],
    returns: [],
    allocations: [],
    reversals: [],
  }
  check.stock = [
    {
      order_line_id: 'ordered',
      ordered_qty: 10,
      received_qty: 10,
      returned_qty: 0,
      allocated_qty: 0,
      receipt_available: 10,
      order_available: 10,
      lots: [
        {
          receipt_id: 'r1',
          receipt_line_id: 'lot',
          order_line_id: 'ordered',
          received_at: check.as_of,
          received_qty: 10,
          returned_qty: 0,
          allocated_qty: 0,
          available: 10,
          allocation_ids: [],
          decision_ids: [],
        },
      ],
    },
  ]
  check.allocation_plan = [
    { invoice_line_id: 'row', order_line_id: 'ordered', receipt_line_id: 'lot', qty: 10 },
  ]
  view.allowed_actions = ['accept_with_reason', 'dispute', 'recheck', 'export']
  return view
}

it('согласование включает версию проверенного плана, ссылка ведёт к партии', async () => {
  const view = withReceipts()
  const send = vi.spyOn(api, 'decide').mockResolvedValue(view)
  const { user } = launch(view)
  const panel = await screen.findByRole('region', { name: 'Покрытие по партиям' })
  expect(panel).toHaveTextContent('План распределения')
  expect(panel).toHaveTextContent('10.03.2026 01:05:00.001034 UTC+05:30')
  expect(screen.getByRole('columnheader', { name: 'Свободно на складе' })).toBeVisible()
  expect(screen.getByRole('cell', { name: '10 шт' })).toBeVisible()
  expect(screen.getByRole('link', { name: /GR-57.*строка 12/ })).toHaveAttribute(
    'href',
    '/api/v1/receipts/r1/original',
  )
  await user.click(screen.getByRole('button', { name: 'Принять решение' }))
  expect(screen.getByRole('dialog')).toHaveTextContent('GR-57')
  await user.type(screen.getByLabelText('Основание по вопросу 1'), 'Согласование цены')
  await user.click(screen.getByRole('button', { name: 'Подтвердить согласование' }))
  await waitFor(() =>
    expect(send).toHaveBeenCalledWith(view, expect.objectContaining({ expected_ledger_revision: 7 })),
  )
})

it('нет данных склада отличается от нулевого остатка, приход доступен', async () => {
  const view = withReceipts()
  view.allowed_actions = ['recheck', 'dispute', 'export']
  view.check!.allocation_plan = []
  view.check!.stock![0]!.receipt_available = null
  view.check!.stock![0]!.received_qty = 0
  view.check!.stock![0]!.lots = []
  view.inventory!.receipts = []
  view.check!.pairs = []
  view.check!.is_partial = true
  view.check!.amounts = null
  view.check!.accept_allowed = false
  view.check!.findings[0]!.code = 'RECEIPT_MISSING'
  launch(view)
  const panel = await screen.findByRole('region', { name: 'Покрытие по партиям' })
  expect(panel).toHaveTextContent('Нет данных склада')
  expect(panel).not.toHaveTextContent('Принято 0')
  expect(panel).not.toHaveTextContent('0,00')
  expect(screen.getByRole('button', { name: 'Добавить приёмку' })).toBeEnabled()
  expect(screen.queryByRole('button', { name: 'Принять решение' })).not.toBeInTheDocument()
})

it('старому плану нужна повторная сверка, даже если доступен номер новой ревизии', async () => {
  const view = withReceipts()
  view.check!.stock_changed = true
  view.check!.freshness = 'stale'
  view.check!.accept_allowed = false
  view.current_ledger_revision = 8
  view.allowed_actions = ['link_order', 'recheck', 'export']
  launch(view)
  const panel = await screen.findByRole('region', { name: 'Покрытие по партиям' })
  expect(panel).toHaveTextContent('Остатки изменились')
  expect(panel).toHaveTextContent('7')
  expect(panel).toHaveTextContent('8')
  expect(screen.queryByRole('button', { name: 'Принять решение' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Добавить приёмку' })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Проверить заново' })).toBeEnabled()
})

it('складские команды недоступны для проверки по полному заказу', async () => {
  launch()
  expect(await screen.findByText(/Склад не проверялся/)).toBeVisible()
  expect(screen.queryByRole('region', { name: 'Покрытие по партиям' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Добавить приёмку' })).not.toBeInTheDocument()
})

it('при конфликте складской версии пересчёт не принимает новый план и сохраняет старый текст', async () => {
  const view = withReceipts()
  const changed = withReceipts()
  changed.current_ledger_revision = 8
  changed.check!.stock_changed = true
  changed.check!.freshness = 'stale'
  changed.allowed_actions = ['recheck', 'export']
  const fresh = withReceipts()
  fresh.current_ledger_revision = 8
  fresh.check!.input_versions!.ledger_revision = 8
  fresh.check!.id = 'next'
  fresh.revision = 5
  const send = vi
    .spyOn(api, 'decide')
    .mockRejectedValue(new ApiError(409, { code: 'STALE_ALLOCATION', message: 'Остатки изменились' }))
  const recheck = vi.spyOn(api, 'recheck').mockResolvedValue(fresh)
  const { user } = launch(view)
  await user.click(await screen.findByRole('button', { name: 'Принять решение' }))
  await user.type(screen.getByLabelText('Основание по вопросу 1'), 'Старая записка')
  await user.click(screen.getByRole('button', { name: 'Подтвердить согласование' }))
  vi.mocked(api.getInvoice).mockResolvedValue(changed)
  await user.click(await screen.findByRole('button', { name: 'Сравнить версии' }))
  await user.click(await screen.findByRole('button', { name: 'Пересчитать по текущим остаткам' }))
  expect(await screen.findByText('Старая записка')).toBeVisible()
  expect(screen.getByLabelText('Основание по вопросу 1')).toHaveValue('')
  expect(screen.getByRole('button', { name: 'Подтвердить согласование' })).toBeDisabled()
  expect(send).toHaveBeenCalledOnce()
  expect(recheck).toHaveBeenCalledWith(changed)
})

it('дефицит после решения отделён от остатка исходной сверки', async () => {
  const view = withReceipts()
  view.check!.decision_status = 'accepted'
  view.check!.check_status = 'matched'
  view.check!.findings = []
  view.allowed_actions = ['export']
  view.current_ledger_revision = 9
  view.stock_warnings = [
    { code: 'RETURN_CONFLICT', available: -1, order_line_id: 'ordered', receipt_line_id: 'lot' },
  ]
  launch(view)
  const panel = await screen.findByRole('region', { name: 'Покрытие по партиям' })
  expect(panel).toHaveTextContent('Сейчас · журнал 9')
  expect(panel).toHaveTextContent('Остаток −1 шт')
  expect(panel).toHaveTextContent('При сверке на складе 10 шт')
  expect(screen.getByRole('columnheader', { name: 'Остаток при сверке' })).toBeVisible()
  expect(screen.queryByText('Нет расхождений')).not.toBeInTheDocument()
  expect(screen.queryByText('Совпало')).not.toBeInTheDocument()
})

it('при переключении с согласования на спор видно, что товар останется свободным', async () => {
  const view = withReceipts()
  const send = vi.spyOn(api, 'decide').mockResolvedValue(view)
  const { user } = launch(view)
  await user.click(await screen.findByRole('button', { name: 'Принять решение' }))
  expect(screen.getByRole('dialog')).toHaveTextContent(
    'После согласования количество по плану будет занято.',
  )
  await user.click(screen.getByRole('button', { name: 'Оспорить' }))
  expect(screen.getByRole('dialog')).toHaveTextContent('Спор сохранится без изменения остатков.')
  expect(screen.getByRole('dialog')).not.toHaveTextContent('будет занято')
  await user.type(screen.getByLabelText('Причина спора'), 'Требуется уточнение')
  await user.click(screen.getByRole('button', { name: 'Подтвердить спор' }))
  await waitFor(() =>
    expect(send).toHaveBeenCalledWith(view, {
      decision: 'disputed',
      expected_ledger_revision: 7,
      reason: 'Требуется уточнение',
      check_id: view.check!.id,
    }),
  )
})

it.each([8, null])('лимит заказа сохраняется при остатке приёмки %s', async (free) => {
  const view = withReceipts()
  view.allowed_actions = ['dispute', 'recheck', 'export']
  const check = view.check!
  const line = check.stock![0]!
  line.order_available = 9
  line.receipt_available = free
  line.received_qty = free ?? 0
  if (free === null) {
    line.lots = []
    view.inventory!.receipts = []
  } else {
    line.lots[0]!.available = free
    line.lots[0]!.received_qty = free
  }
  check.allocation_plan = []
  check.accept_allowed = false
  check.findings = ['ORDER_QTY_EXCEEDED', free === null ? 'RECEIPT_MISSING' : 'RECEIPT_QTY_SHORT'].map(
    (code, index) => ({
      ...check.findings[0]!,
      id: 'issue' + index,
      code,
      blocking: true,
      order_line_id: 'ordered',
    }),
  )
  const { user } = launch(view)
  const panel = await screen.findByRole('region', { name: 'Покрытие по партиям' })
  for (const index of [0, 1]) {
    if (index) await user.click(screen.getByRole('button', { name: 'Следующий вопрос' }))
    expect(panel).toHaveTextContent('На 1 шт. больше остатка заказа')
    expect(panel).toHaveTextContent(
      free === null ? 'Нет данных склада' : '2 шт. без подтверждения приёмки',
    )
    expect(screen.queryByRole('button', { name: 'Принять решение' })).not.toBeInTheDocument()
  }
})

it('при возвращении к счёту не показывает план из кэша до ответа сервера', async () => {
  const old = withReceipts()
  const changed = withReceipts()
  changed.check!.freshness = 'stale'
  changed.check!.stock_changed = true
  changed.allowed_actions = ['recheck', 'export']
  changed.current_ledger_revision = 8
  launch(changed, old)
  expect(screen.queryByRole('button', { name: 'Принять решение' })).not.toBeInTheDocument()
  expect(await screen.findByText(/Остатки изменились · журнал/)).toBeVisible()
  expect(api.getInvoice).toHaveBeenCalledOnce()
})

it('после отказа в доступе первоначальное содержимое не показывается из кэша', async () => {
  vi.spyOn(api, 'getInvoice').mockRejectedValueOnce(
    new ApiError(403, { code: 'DENIED', message: 'Доступ закрыт' }),
  )
  launch(withReceipts(), withReceipts())
  expect(await screen.findByRole('alert')).toBeVisible()
  expect(screen.queryByRole('region', { name: 'Покрытие по партиям' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Принять решение' })).not.toBeInTheDocument()
})

it('снимок v1.0 со складским режимом не выдаёт неподдержанный расчёт за приёмку', async () => {
  const view = withReceipts()
  delete view.inventory
  view.allowed_actions = ['recheck', 'export', 'link_order']
  const check = view.check!
  delete check.stock
  delete check.allocation_plan
  delete check.input_versions!.ledger_revision
  check.policy_version = '1.0'
  check.check_status = 'blocked'
  check.stock_changed = true
  check.freshness = 'stale'
  check.accept_allowed = false
  check.findings[0]!.code = 'UNSUPPORTED_TERMS'
  check.findings[0]!.path = 'order.mode'
  check.pairs = []
  check.amounts = null
  check.is_partial = true
  launch(view)
  expect(await screen.findByText(/Склад не проверялся в версии 1.0/)).toBeVisible()
  expect(screen.queryByText('Сверка с приёмкой')).not.toBeInTheDocument()
  expect(screen.queryByRole('region', { name: 'Покрытие по партиям' })).not.toBeInTheDocument()
  expect(screen.queryByRole('columnheader', { name: 'Остаток при сверке' })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Проверить заново' })).toBeEnabled()
  expect(screen.queryByRole('button', { name: 'Принять решение' })).not.toBeInTheDocument()
})
