import { useState, useDeferredValue } from 'react'
import { Link } from 'react-router-dom'
import { Download, History, PackageCheck, Undo2 } from 'lucide-react'
import type { Types } from '../../api/client'
import { receiptTime } from '../../app/format'
import { SearchBox } from '../../components/ui'

type Balance = Types['Balance']
type Line = Types['StockLine']
type Lot = Types['Lot']
const stamp = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'short', timeStyle: 'medium' })
export const moment = (value: string) => stamp.format(new Date(value))
const cut = (at: string) => '?' + new URLSearchParams({ as_of: at }).toString()

function StockLine({
  line,
  historical,
  onReturn,
}: {
  line: Line
  historical: boolean
  onReturn: (lot: Lot) => void
}) {
  const conflict = line.lots.some((l) => l.available < 0)
  return (
    <article className="card stock-line">
      <header className="stock-intro">
        <div>
          <span className="stock-sku">{line.sku}</span>
          <h2>{line.name}</h2>
        </div>
        <dl className="stock-figures">
          <div>
            <dt>В заказе</dt>
            <dd>
              {line.ordered_qty} {line.unit}
            </dd>
          </div>
          <div>
            <dt>Получено</dt>
            <dd>
              {line.received_qty} {line.unit}
            </dd>
          </div>
          <div>
            <dt>Возвращено</dt>
            <dd>
              {line.returned_qty} {line.unit}
            </dd>
          </div>
          <div>
            <dt>Распределено</dt>
            <dd>
              {line.allocated_qty} {line.unit}
            </dd>
          </div>
          <div>
            <dt>Свободно в заказе</dt>
            <dd className={line.order_available < 0 ? 'negative' : ''}>
              {line.order_available} {line.unit}
            </dd>
          </div>
          <div className={conflict ? 'stock-low' : 'stock-ok'}>
            <dt>Свободно на складе</dt>
            <dd className="stock-free">
              {line.receipt_available === null
                ? 'Нет сведений'
                : line.receipt_available + ' ' + line.unit}
            </dd>
          </div>
        </dl>
      </header>
      {line.order_available < 0 && (
        <p className="alert warning">
          В счётах распределено больше, чем в версии заказа. Пересмотрите согласования.
        </p>
      )}
      {conflict && (
        <p className="alert warning">
          Возврат затронул распределённые единицы. Проверьте согласованные счета этой партии.
        </p>
      )}
      {line.lots.length === 0 ? (
        <p className="stock-empty">У позиции пока нет проведённых приёмок.</p>
      ) : (
        line.lots.map((lot) => (
          <section
            className="lot"
            key={lot.receipt_line_id}
            aria-label={'Приёмка ' + lot.receipt_number}
          >
            <div className="lot-summary">
              <div className="lot-heading">
                <PackageCheck />
                <div>
                  <h3>
                    {lot.receipt_number} · {receiptTime(lot)}
                  </h3>
                  <p className="muted note">
                    Проведено {moment(lot.posted_at)} · Запись {lot.ledger_revision}
                  </p>
                </div>
              </div>
              <div className="lot-amount">
                <span>
                  Получено <b>{lot.received_qty}</b>
                </span>
                <span>
                  Возвраты <b>{lot.returned_qty}</b>
                </span>
                <span>
                  Распределено <b>{lot.allocated_qty}</b>
                </span>
                <span className={lot.available < 0 ? 'negative' : ''}>
                  Свободно{' '}
                  <b>
                    {lot.available} {line.unit}
                  </b>
                </span>
              </div>
              {!historical && lot.returned_qty < lot.received_qty && (
                <button className="button" onClick={() => onReturn(lot)}>
                  <Undo2 />
                  Оформить возврат
                </button>
              )}
            </div>
            <div className="row lot-links">
              <a download className="link" href={'/api/v1/receipts/' + lot.receipt_id + '/original'}>
                <Download />
                Исходный XLSX · строка {lot.source_row}
              </a>
              <Link
                className="link"
                aria-label={'Срез после приёмки ' + lot.receipt_number}
                to={cut(lot.posted_at)}
              >
                <History />
                Срез после приёмки
              </Link>
            </div>
            {lot.allocations.map((item) => (
              <div className="lot-movement" key={item.allocation_id}>
                <span>
                  <Link className="link" to={'/checks/' + item.check_id}>
                    Счёт № {item.invoice_number ?? 'без номера'} · {item.qty} {line.unit}
                  </Link>
                  {item.reversal ? ' · Отменено' : ' · Согласовано'}
                </span>
                <Link className="link" to={cut(item.posted_at)}>
                  После согласования · {moment(item.posted_at)}
                </Link>
                {item.reversal ? (
                  <Link className="link" to={cut(item.reversal.posted_at)}>
                    После сторно · {moment(item.reversal.posted_at)}
                  </Link>
                ) : (
                  !historical && (
                    <Link className="link" to={'/invoices/' + item.invoice_id}>
                      Перейти к решению
                    </Link>
                  )
                )}
              </div>
            ))}
            {lot.returns.map((ret) => (
              <div className="lot-return" key={ret.return_id}>
                <span>
                  <b>
                    Возврат {ret.return_number} · −{ret.qty} {line.unit}
                  </b>{' '}
                  · {moment(ret.returned_at)}
                </span>
                <p>{ret.reason}</p>
                <Link className="link" to={cut(ret.posted_at)}>
                  Срез после возврата {ret.return_number}
                </Link>
              </div>
            ))}
          </section>
        ))
      )}
    </article>
  )
}

export function BalanceLines({
  balance,
  onReturn,
}: {
  balance: Balance
  onReturn: (lot: Lot, line: Line) => void
}) {
  const [query, search] = useState('')
  const [count, show] = useState(25)
  const term = useDeferredValue(query).trim().toLocaleLowerCase()
  const matching = balance.lines.filter(
    (l) =>
      !term ||
      [l.sku, l.name, ...l.lots.map((r) => r.receipt_number)].some((x) =>
        x.toLocaleLowerCase().includes(term),
      ),
  )
  return (
    <>
      {balance.lines.length > 1 && (
        <div className="split">
          <SearchBox
            label="Поиск по артикулу, названию или приёмке"
            value={query}
            onChange={(v) => {
              search(v)
              show(25)
            }}
          />
          <p className="muted note" role="status">
            Найдено позиций {matching.length} из {balance.lines.length}
          </p>
        </div>
      )}
      {matching.slice(0, count).map((l) => (
        <StockLine
          key={l.order_line_id}
          line={l}
          historical={balance.historical}
          onReturn={(lot) => onReturn(lot, l)}
        />
      ))}
      {matching.length > count && (
        <button className="button" onClick={() => show((n) => n + 25)}>
          Ещё позиции
        </button>
      )}
    </>
  )
}
