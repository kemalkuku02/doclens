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
  const button = screen.getByRole('button', { name: 'Цена по счёту, строка 999' })
  expect(button).toHaveClass('selected')
  await user.click(button)
  expect(onSelect).toHaveBeenCalledWith(expect.objectContaining({ id: 'p998' }))
})
