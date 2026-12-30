import { useState } from 'react'
import { Link } from 'react-router-dom'
import {
  AlertTriangle,
  CalendarClock,
  Download,
  FilePlus2,
  PackageCheck,
  Warehouse,
} from 'lucide-react'
import type { InvoiceView, Types } from '../../api/client'
import { money, receiptTime, when } from '../../app/format'
import { CutoffForm } from '../receipts/StockForms'
import './AllocationPanel.css'

export type StockActions = {
  busy: boolean
  receive: () => void
  compare: (at: string) => void
}

export function StockWarnings({ data }: { data: InvoiceView }) {
  if (!data.stock_warnings?.length) return null
  return (
    <div role="alert" className="allocation-warning">
      <strong>
        <AlertTriangle /> Согласование требует пересмотра
      </strong>
      <p>Сейчас · журнал {data.current_ledger_revision}</p>
      {data.stock_warnings.map((w) => {
        const line = data.order?.lines.find((l) => l.line_id === w.order_line_id)
        const source = data.inventory?.receipts.find((r) =>
          r.lines.some((l) => l.receipt_line_id === w.receipt_line_id),
        )
        return (
          <p key={w.receipt_line_id ?? w.order_line_id}>
            {line?.sku} ·{' '}
            {source ? 'Возврат по приёмке ' + source.receipt_number : 'Изменилось количество в заказе'}.{' '}
            Остаток {String(w.available).replace('-', '−')} {line?.unit}.
          </p>
        )
      })}
      <p>Проверьте документы и при необходимости отмените решение с указанием причины.</p>
    </div>
  )
}

export function DecisionPlan({ data, reverse = false }: { data: InvoiceView; reverse?: boolean }) {
  const check = data.check!
  if (check.mode !== 'three_way' || !data.inventory) return null
  const lines = new Map(data.order?.lines.map((l) => [l.line_id, l]))
  const sources = new Map(
    data.inventory?.receipts.flatMap((r) =>
      r.lines.map(
        (l) =>
          [
            l.receipt_line_id,
            r.time_precision === 'instant'
              ? r.receipt_number + ' · ' + receiptTime(r)
              : r.receipt_number,
          ] as const,
      ),
    ),
  )
  const posted = data.decisions?.at(-1)?.allocations
  const rows = reverse ? posted : check.allocation_plan
  return (
    <>
      <StockWarnings data={data} />
      <div className="decision-stock">
        <div>
          <strong>
            {reverse && posted?.length
              ? 'К отмене'
              : check.stock_changed
                ? 'План устарел'
                : rows?.length
                  ? 'План распределения'
                  : 'Без распределения'}
          </strong>
          <span>
            Журнал {check.input_versions?.ledger_revision ?? '—'}
            {data.current_ledger_revision != null &&
            data.current_ledger_revision !== check.input_versions?.ledger_revision
              ? ' → ' + data.current_ledger_revision
              : ''}
          </span>
        </div>
        {!!rows?.length && (
          <ul aria-label="Распределение по приёмкам" tabIndex={rows.length > 3 ? 0 : undefined}>
            {rows.map((a) => {
              const line = lines.get(a.order_line_id)
              return (
                <li key={a.invoice_line_id + a.receipt_line_id}>
                  <span>
                    {line?.sku} · {sources.get(a.receipt_line_id)}
                  </span>
                  <b>
                    {a.qty} {line?.unit}
                  </b>
                </li>
              )
            })}
          </ul>
        )}
      </div>
    </>
  )
}

function Differences({
  pair,
  unit,
  currency,
}: {
  pair?: Types['ComparedLine']
  unit: string
  currency?: string | null
}) {
  if (!pair) return null
  const { price_delta, quantity_delta } = pair.amounts
  if (price_delta === '0.00' && quantity_delta === '0.00') return null
  return (
    <dl className="allocation-deltas">
      {price_delta !== '0.00' && (
        <div>
          <dt>
            Изменение цены · {pair.covered} {unit}
          </dt>
          <dd>{money(price_delta, true, currency)}</dd>
        </div>
      )}
      {quantity_delta !== '0.00' && (
        <div>
          <dt>Сверх подтверждённого количества</dt>
          <dd>{money(quantity_delta, true, currency)}</dd>
        </div>
      )}
    </dl>
  )
}

type Props = {
  data: InvoiceView
  lineId?: string | null
  orderLineId?: string | null
  actions?: StockActions
}
export function AllocationPanel({ data, lineId, orderLineId, actions }: Props) {
  const [cutoff, showCutoff] = useState(false)
  const check = data.check!
  const order = data.order
  if (check.mode !== 'three_way' || !order) return null
  const invoice = data.invoice?.lines
  const active = lineId ?? (invoice?.length === 1 ? invoice[0]?.line_id : undefined)
  const pair = check.pairs.find((p) => p.line_id === active)
  const related = check.findings.find((f) => f.line_id === active && f.order_line_id)
  const orderKey = pair?.order_line_id ?? orderLineId ?? related?.order_line_id
  const balance = check.stock?.find((b) => b.order_line_id === orderKey)
  const item = invoice?.find((l) => l.line_id === active)
  const ordered = order.lines.find((l) => l.line_id === orderKey)
  const unit = item?.unit ?? ordered?.unit ?? 'шт'
  const requested = item?.qty
  const free = balance?.receipt_available
  const shortage = requested != null && free != null && free >= 0 ? Math.max(0, requested - free) : 0
  const lack =
    balance != null && requested != null ? Math.max(0, requested - balance.order_available) : 0
  const decision = data.decisions?.at(-1)
  const applied = decision?.allocations
  const reversed = decision?.reversals
  const plan = applied ?? reversed ?? check.allocation_plan ?? []
  const used = new Map(
    plan.filter((p) => p.invoice_line_id === active).map((p) => [p.receipt_line_id, p.qty]),
  )
  const source = new Map(
    data.inventory?.receipts.flatMap((r) =>
      r.lines.map((l) => [l.receipt_line_id, { ...l, header: r }] as const),
    ),
  )
  const revision = check.input_versions?.ledger_revision
  const stale = check.stock_changed
  const conflicting =
    balance && (balance.order_available < 0 || balance.lots.some((l) => l.available < 0))
  const warehouse = '/orders/' + order.order_id + '/receipts'
  const asOf = '?' + new URLSearchParams({ as_of: check.as_of }).toString()
  const available =
    !!actions &&
    check.freshness === 'current' &&
    !check.historical &&
    data.allowed_actions.includes('recheck') &&
    check.decision_status === 'pending'
  const excess = lack && !conflicting ? `На ${lack} ${unit}. больше остатка заказа` : null
  function heading() {
    if (reversed?.length) return 'Распределение отменено'
    if (applied?.length) return 'Распределено по решению'
    if (conflicting) return 'Нужно пересмотреть распределения'
    if (!balance) return 'Сверка с приёмками'
    if (free == null) return 'Нет данных склада'
    if (shortage) return `${shortage} ${unit}. без подтверждения приёмки`
    if (excess) return excess
    return used.size ? 'План распределения' : 'Остатки при сверке'
  }
  const title = heading()
  const warning = Boolean(
    shortage || lack || conflicting || stale || free === null || data.stock_warnings?.length,
  )
  const lots = balance?.lots ?? []
  const renderLot = (lot: Types['CheckedLot']) => {
    const ref = source.get(lot.receipt_line_id)
    if (!ref) return <p key={lot.receipt_line_id}>Нет ссылки на накладную</p>
    const qty = used.get(lot.receipt_line_id)
    return (
      <div key={lot.receipt_line_id} className="alloc-lot">
        <a
          className="link"
          download
          href={'/api/v1/receipts/' + ref.header.receipt_id + '/original'}
          title={'Скачать накладную от ' + receiptTime(ref.header)}
        >
          <Download />
          {ref.header.receipt_number} · строка {ref.source_row}
        </a>
        <span className={ref.header.time_precision === 'instant' ? 'alloc-instant' : undefined}>
          {receiptTime(ref.header)}
        </span>
        <span>
          {qty != null ? (applied ? 'Зачтено' : reversed ? 'Сторно' : 'План') : 'Свободно'}{' '}
          <b>
            {qty ?? lot.available} {unit}
          </b>
        </span>
      </div>
    )
  }
  return (
    <section
      className={'allocation-panel' + (warning ? ' allocation-attention' : '')}
      aria-label="Покрытие по партиям"
    >
      <StockWarnings data={data} />
      {stale && (
        <div className="alloc-changed" role="status">
          <AlertTriangle />
          Остатки изменились · журнал {revision} → {data.current_ledger_revision}. Проверьте заново.
        </div>
      )}
      <div className="allocation-head">
        <h3>
          {warning ? <AlertTriangle /> : <PackageCheck />}
          {title}
        </h3>
        {balance && requested != null && free != null && !conflicting && (
          <span>
            {applied || reversed
              ? 'При сверке'
              : balance.returned_qty || balance.allocated_qty || free > requested || lack
                ? 'Покрыто'
                : 'Принято'}{' '}
            {Math.min(free, requested, balance.order_available)} из {requested}
          </span>
        )}
      </div>
      {excess && title !== excess && <strong className="allocation-excess">{excess}</strong>}
      {balance && (
        <div className="allocation-facts">
          <span>{ordered?.sku}</span>
          <span>
            В заказе {balance.order_available} {unit}
          </span>
          <span>{free === null ? 'Нет приёмок' : 'При сверке на складе ' + free + ' ' + unit}</span>
          <span>
            Срез {revision ?? '—'} · {when(check.as_of)}
          </span>
        </div>
      )}
      <Differences pair={pair} unit={unit} currency={data.invoice?.currency} />
      {lots.slice(0, 3).map(renderLot)}
      {lots.length > 3 && (
        <details>
          <summary>Ещё партии ({lots.length - 3})</summary>
          {lots.slice(3).map(renderLot)}
        </details>
      )}
      <div className="allocation-actions">
        <Link to={warehouse + (!actions || check.historical ? asOf : '')} className="link">
          <Warehouse />
          {!actions || check.historical ? 'Остатки на дату' : 'Приёмки и остатки'}
        </Link>
        {/* Keep the trigger focused while fetching balances, so the dialog can return focus. */}
        {available && (
          <button
            className="link"
            aria-disabled={actions.busy}
            onClick={() => {
              if (!actions.busy) actions.receive()
            }}
          >
            <FilePlus2 />
            Добавить приёмку
          </button>
        )}
        {available && (
          <button className="link" disabled={actions.busy} onClick={() => showCutoff(true)}>
            <CalendarClock />
            На дату
          </button>
        )}
      </div>
      {available && cutoff && (
        <CutoffForm
          at={check.as_of}
          onClose={() => showCutoff(false)}
          select={(at) => {
            showCutoff(false)
            actions.compare(at)
          }}
        />
      )}
    </section>
  )
}
