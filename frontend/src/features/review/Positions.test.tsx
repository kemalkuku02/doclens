import { it, expect, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { render, screen } from '@testing-library/react'
import { Positions } from './Positions'
import { documentView } from '../../test/review'
it('для тысячи позиций ограничивает DOM и сохраняет выбор по идентификатору после поиска', async () => {
  const data = documentView(),
    user = userEvent.setup(),
    onSelect = vi.fn()
  const line = data.invoice!.lines[0]!,
    field = data.fields[0]!
  data.invoice!.lines = Array.from({ length: 1000 }, (_, i) => ({
    ...line,
    line_id: 'l' + i,
    sku: 'Z-' + i,
  }))
  data.fields = data.invoice!.lines.map((l, i) => ({
    ...field,
    line_id: l.line_id ?? null,
    id: 'p' + i,
    path: 'invoice.lines.' + i + '.price',
  }))
  data.check!.findings = []
  data.check!.pairs = []
  data.order = null
  const { container } = render(
    <Positions data={data} selected={data.fields[998]} onSelect={onSelect} />,
  )
  expect(container.querySelectorAll('tbody tr').length).toBeLessThan(80)
  expect(screen.getByRole('table')).toHaveAttribute('aria-rowcount', '1001')
  await user.type(screen.getByRole('searchbox', { name: 'Найти позицию' }), 'Z-998')
  const button = screen.getByRole('button', { name: /^5\s700,00\s₽ · Цена по счёту, строка 999$/ })
  expect(button).toHaveClass('selected')
  await user.click(button)
  expect(onSelect).toHaveBeenCalledWith(expect.objectContaining({ id: 'p998' }))
})

it('обязательная строка и следующая из выборки идут перед остальными, фильтр показывает скрытые вопросы', async () => {
  const data = documentView(),
    user = userEvent.setup()
  const line = data.invoice!.lines[0]!,
    field = data.fields[0]!
  data.invoice!.lines = Array.from({ length: 3 }, (_, n) => ({
    ...line,
    line_id: 'l' + n,
    sku: 'S' + n,
  }))
  data.fields = data.invoice!.lines.map((l, i) => ({
    ...field,
    id: 'p' + i,
    line_id: l.line_id!,
    path: 'invoice.lines.' + i + '.price',
  }))
  data.check!.findings[0]!.line_id = 'l1'
  data.check!.findings[0]!.field_id = 'p1'
  data.review_queue = {
    policy: 'rules-1',
    eligible: 2,
    budget: 20,
    mandatory: [],
    additional: [
      {
        path: data.fields[2]!.path,
        field_id: 'p2',
        page_no: 1,
        reason: 'Проверить',
        finding_id: null,
        confidence: 0.9,
        total_delta: null,
      },
    ],
  }
  render(<Positions data={data} onSelect={vi.fn()} />)
  const order = () =>
    screen
      .getAllByRole('button', { name: /Цена по счёту/ })
      .map((x) => x.getAttribute('aria-label')?.slice(-1))
  expect(order()).toEqual(['2', '3', '1'])
  await user.selectOptions(screen.getByLabelText('Сортировка строк'), 'original')
  expect(order()).toEqual(['1', '2', '3'])
  await user.type(screen.getByRole('searchbox'), 'S2')
  expect(screen.getByText(/Скрыто спорных строк — 1/)).toBeVisible()
})
