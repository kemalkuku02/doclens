import { useMemo, useState, useLayoutEffect, useRef } from 'react'
import { useVirtualizer } from '@tanstack/react-virtual'
import { AlertCircle, Search } from 'lucide-react'
import type { Field, InvoiceView } from '../../api/client'
import { money } from '../../app/format'
import { display, fieldLabel, isUncertain } from './fields'

export function Positions({
  data,
  selected,
  onSelect,
}: {
  data: InvoiceView
  selected?: Field
  onSelect: (field: Field) => void
}) {
  const [filter, setFilter] = useState('all')
  const [search, setSearch] = useState('')
  const [prioritize, setPriority] = useState(true)
  const check = data.check!
  const { list, header, unused } = useMemo(() => {
    const map = new Map(data.fields.map((f) => [f.path, f]))
    const pairs = new Map(check.pairs.map((p) => [p.line_id, p]))
    const orders = new Map(data.order?.lines.map((l) => [l.line_id, l]))
    const balances = new Map(check.stock?.map((row) => [row.order_line_id, row]))
    // A missing receipt blocks the monetary pair but still identifies the order line.
    const stockLinks = new Map(
      check.findings
        .filter(
          (f) =>
            f.line_id &&
            f.order_line_id &&
            ['RECEIPT_MISSING', 'ALLOCATION_CONFLICT', 'RETURN_CONFLICT'].includes(f.code),
        )
        .map((f) => [f.line_id, f.order_line_id]),
    )
    const open = check.decision_status !== 'accepted' && !data.closed_as
    const issues = new Set(open ? check.findings.map((f) => f.line_id) : [])
    const additional = new Map(
      (open ? (data.review_queue?.additional ?? []) : []).map((q, i) => [q.field_id, i]),
    )
    const blocked = new Set(check.findings.filter((f) => f.blocking).map((f) => f.line_id))
    const list = (data.invoice?.lines ?? []).map((line, i) => {
      const fields = (name: string) => map.get('invoice.lines.' + i + '.' + name)
      const pair = pairs.get(line.line_id!)
      const orderId = pair?.order_line_id ?? stockLinks.get(line.line_id!)
      const order = orderId ? orders.get(orderId) : undefined
      const balance = orderId ? balances.get(orderId) : undefined
      if (orderId) orders.delete(orderId)
      const values = ['sku', 'name', 'unit', 'qty', 'price', 'line_total', 'vat_rate'].map(fields)
      const uncertain = values.some((f) => f && isUncertain(f))
      const unreviewed = values.some((f) => f && f.verification === 'unreviewed')
      const issue = issues.has(line.line_id!)
      const risk = Math.min(...values.map((f) => (f && additional.get(f.id)) ?? additional.size))
      const priority = !open ? 0 : blocked.has(line.line_id!) ? 0 : uncertain ? 1 : issue ? 2 : 3 + risk
      return { i, line, fields, pair, order, balance, unreviewed, issue, priority }
    })
    return { list, header: data.fields.filter((f) => !f.line_id), unused: [...orders.values()] }
  }, [data, check])
  const filtered = list.filter(
    (item) =>
      (filter === 'all' ||
        (filter === 'issues' && item.issue) ||
        (filter === 'unreviewed' && item.unreviewed)) &&
      [item.line.name, item.line.sku].some(
        (s) => s?.toLowerCase().includes(search.trim().toLowerCase()) || !search,
      ),
  )
  if (prioritize) filtered.sort((a, b) => a.priority - b.priority || a.i - b.i)
  const visible = new Set(filtered)
  const scroller = useRef<HTMLDivElement>(null)
  const virtual = filtered.length > 100
  const rows = useVirtualizer<HTMLDivElement, HTMLTableRowElement>({
    count: filtered.length,
    enabled: virtual,
    getScrollElement: () => scroller.current,
    getItemKey: (i) => filtered[i]?.line.line_id ?? i,
    estimateSize: () => 60,
    initialRect: { width: 1080, height: 260 },
    // The sticky header already takes up space before tbody. Align its first
    // visible row with the start of tbody, without subtracting the header twice.
    overscan: 6,
  })
  const chosen = selected?.line_id ? filtered.findIndex((x) => x.line.line_id === selected.line_id) : -1
  useLayoutEffect(() => {
    if (virtual && chosen >= 0) rows.scrollToIndex(chosen, { align: 'start' })
    else if (chosen >= 0) {
      const parent = scroller.current
      const row = parent?.querySelector('.current-line')
      if (parent && row)
        parent.scrollTop +=
          row.getBoundingClientRect().top -
          parent.getBoundingClientRect().top -
          (parent.clientHeight - row.clientHeight + 38) / 2
    } else if (scroller.current) scroller.current.scrollTop = 0
  }, [rows, virtual, chosen, filter, search, prioritize, selected?.line_id])
  const range = virtual ? rows.getVirtualItems() : []
  const padTop = range[0]?.start ?? 0
  const padBottom = virtual && range.length ? Math.max(0, rows.getTotalSize() - range.at(-1)!.end) : 0
  const items = virtual
    ? range.map(({ index }) => ({ index, item: filtered[index]! }))
    : filtered.map((item, index) => ({ index, item }))
  const hidden = list.filter((item) => item.issue && !visible.has(item)).length
  const cell = (f: Field | undefined, i: number, label?: string) =>
    f ? (
      <button
        className={
          'table-value' +
          (selected?.id === f.id ? ' selected' : '') +
          (isUncertain(f) ? ' uncertain' : '')
        }
        aria-label={
          display(f.field_type, f.effective_value, data.invoice?.currency) +
          ' · ' +
          (label ?? fieldLabel(f) + ', строка ' + (i + 1))
        }
        onClick={() => onSelect(f)}
      >
        {isUncertain(f) && <AlertCircle />}
        {display(f.field_type, f.effective_value, data.invoice?.currency)}
      </button>
    ) : (
      <span>—</span>
    )
  return (
    <section className="positions card" aria-label="Данные счёта">
      <div className="position-toolbar">
        <div className="tabs" role="group" aria-label="Фильтр позиций">
          <button aria-pressed={filter === 'all'} onClick={() => setFilter('all')}>
            Все позиции <span>{list.length}</span>
          </button>
          <button aria-pressed={filter === 'issues'} onClick={() => setFilter('issues')}>
            Спорные <span>{list.filter((i) => i.issue).length}</span>
          </button>
          <button aria-pressed={filter === 'unreviewed'} onClick={() => setFilter('unreviewed')}>
            Не проверены
          </button>
          <button aria-pressed={filter === 'header'} onClick={() => setFilter('header')}>
            Реквизиты
          </button>
          {unused.length > 0 && (
            <button aria-pressed={filter === 'unused'} onClick={() => setFilter('unused')}>
              Без пары · {unused.length}
            </button>
          )}
        </div>
        {filter !== 'header' && filter !== 'unused' && (
          <div className="row table-tools">
            <label className="inline-search">
              <Search />
              <input
                placeholder="Найти позицию"
                aria-label="Найти позицию"
                type="search"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
            </label>
            <select
              aria-label="Сортировка строк"
              value={prioritize ? 'risk' : 'original'}
              onChange={(e) => setPriority(e.target.value === 'risk')}
            >
              <option value="risk">Сначала спорные</option>
              <option value="original">Как в счёте</option>
            </select>
          </div>
        )}
      </div>
      {hidden > 0 && (
        <button
          className="hidden-alert"
          onClick={() => {
            setFilter('all')
            setSearch('')
          }}
        >
          Скрыто спорных строк — {hidden}. Показать все
        </button>
      )}
      <div
        ref={scroller}
        className="table-scroll position-scroll"
        tabIndex={0}
        role="region"
        aria-label="Поля и позиции"
      >
        {filter === 'header' ? (
          <div className="header-fields">
            {header.map((f) => (
              <button
                key={f.id}
                className={'header-field' + (f.id === selected?.id ? ' selected' : '')}
                onClick={() => onSelect(f)}
              >
                <small>{fieldLabel(f)}</small>
                <b>{display(f.field_type, f.effective_value, data.invoice?.currency)}</b>
              </button>
            ))}
          </div>
        ) : filter === 'unused' ? (
          <div className="header-fields">
            {unused.map((l) => (
              <div key={l.line_id} className="header-field">
                <small>Заказ · {l.sku}</small>
                {l.name} · {l.qty} {l.unit} · {money(l.price, false, data.order?.currency)}
              </div>
            ))}
          </div>
        ) : (
          <table className="positions-table" aria-rowcount={filtered.length + 1}>
            <thead>
              <tr>
                <th>Артикул</th>
                <th>Наименование</th>
                <th>Ед.</th>
                <th className="right">Кол-во · заказ / счёт</th>
                {check.mode === 'three_way' && data.inventory && (
                  <th className="right">
                    {check.decision_status === 'pending' &&
                    check.freshness === 'current' &&
                    !check.historical
                      ? 'Свободно на складе'
                      : 'Остаток при сверке'}
                  </th>
                )}
                <th className="right">Цена · заказ / счёт</th>
                <th className="right">Сумма по счёту</th>
                <th className="right">Разница</th>
              </tr>
            </thead>
            <tbody>
              {padTop > 0 && <tr aria-hidden="true" style={{ height: padTop }} />}
              {items.map(({ index, item: { i, line, fields, order, pair, issue, balance } }) => (
                <tr
                  key={line.line_id}
                  aria-rowindex={index + 2}
                  data-index={index}
                  ref={virtual ? rows.measureElement : undefined}
                  className={line.line_id === selected?.line_id ? 'current-line' : ''}
                >
                  <td>
                    {issue && <span className="issue-mark" role="img" aria-label="Есть вопрос" />}
                    {cell(fields('sku'), i)}
                  </td>
                  <td>{cell(fields('name'), i)}</td>
                  <td>{cell(fields('unit'), i)}</td>
                  <td className="right">
                    <span className="muted">{order?.qty ?? '—'} / </span>
                    {cell(fields('qty'), i)}
                  </td>
                  {check.mode === 'three_way' && data.inventory && (
                    <td
                      className={
                        'right' +
                        (balance?.receipt_available != null &&
                        line.qty != null &&
                        balance.receipt_available < line.qty
                          ? ' strong delta'
                          : '')
                      }
                    >
                      {!balance
                        ? '—'
                        : balance.receipt_available === null
                          ? 'Нет данных'
                          : balance.receipt_available + ' ' + (order?.unit ?? line.unit ?? '')}
                    </td>
                  )}
                  <td className="right">
                    <span className="muted">{money(order?.price, false, data.order?.currency)} / </span>
                    {cell(fields('price'), i, 'Цена по счёту, строка ' + (i + 1))}
                  </td>
                  <td className="right">{cell(fields('line_total'), i)}</td>
                  <td
                    className={
                      'right strong' + (pair && pair.amounts.total_delta !== '0.00' ? ' delta' : '')
                    }
                  >
                    {money(pair?.amounts.total_delta, true, data.invoice?.currency)}
                  </td>
                </tr>
              ))}
              {padBottom > 0 && <tr aria-hidden="true" style={{ height: padBottom }} />}
            </tbody>
          </table>
        )}
        {!filtered.length && filter !== 'header' && filter !== 'unused' && (
          <p className="nothing">Нет позиций для показа</p>
        )}
      </div>
    </section>
  )
}
