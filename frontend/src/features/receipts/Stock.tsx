import { useDeferredValue, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import {
  ArrowLeft,
  CalendarClock,
  Download,
  FileSpreadsheet,
  History,
  PackageCheck,
  RefreshCw,
  Undo2,
  Warehouse,
} from 'lucide-react'
import { api, type Types } from '../../api/client'
import { useWorkspace } from '../../app/context'
import { day, mode } from '../../app/format'
import { Busy, ErrorBox, SearchBox } from '../../components/ui'
import { ReceiptImport } from './ReceiptImport'
import { CutoffForm, ModeForm, ReturnForm } from './StockForms'
import './Stock.css'

type Balance = Types['Balance']
type Line = Types['StockLine']
type Lot = Types['Lot']
type Dialog =
  | { kind: 'receipt' | 'mode' | 'cutoff'; balance: Balance }
  | { kind: 'return'; balance: Balance; lot: Lot; line: Line }
const stamp = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'short', timeStyle: 'medium' })
const moment = (value: string) => stamp.format(new Date(value))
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
                    {lot.receipt_number} · {day(lot.receipt_date)}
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

function Lines({ balance, onReturn }: { balance: Balance; onReturn: (lot: Lot, line: Line) => void }) {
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

export function Stock() {
  const { id = '' } = useParams()
  const [params, setParams] = useSearchParams()
  const at = params.get('as_of') || undefined
  const { notify } = useWorkspace()
  const cache = useQueryClient()
  const [dialog, open] = useState<Dialog>()
  const query = useQuery({
    queryKey: ['orders', 'stock', id, at],
    queryFn: ({ signal }) => api.balance(id, at, signal),
    retry: false,
  })
  const balance = query.data
  function refresh() {
    open(undefined)
    void cache.invalidateQueries({ queryKey: ['orders'] })
    void cache.invalidateQueries({ queryKey: ['invoice'] })
    void cache.invalidateQueries({ queryKey: ['invoices'] })
  }
  function done(message: string) {
    refresh()
    notify(message)
  }
  const active = balance?.mode === 'three_way'
  const hasLots = balance?.lines.some((line) => line.lots.length)
  const canChange = balance && !balance.historical && !hasLots && !balance.active_obligations.length
  const current = (
    <Link className="button" to={'/orders/' + id + '/receipts'}>
      Текущие остатки
    </Link>
  )
  return (
    <div className="page stack stock-page">
      <Link className="link" to="/orders">
        <ArrowLeft />
        Все заказы
      </Link>
      <div className="page-heading">
        <div>
          <h1>Приёмки и остатки</h1>
          {balance && (
            <p>
              Заказ № {balance.order_number} · {balance.supplier_name}
            </p>
          )}
        </div>
        {balance && !query.isError && (
          <div className="row">
            <button className="button" onClick={() => open({ kind: 'cutoff', balance })}>
              <CalendarClock />
              На дату
            </button>
            {balance.historical ? (
              current
            ) : active ? (
              <button className="button primary" onClick={() => open({ kind: 'receipt', balance })}>
                <FileSpreadsheet />
                Загрузить приёмку
              </button>
            ) : canChange ? (
              <button className="button primary" onClick={() => open({ kind: 'mode', balance })}>
                <Warehouse />
                Подключить склад
              </button>
            ) : null}
          </div>
        )}
      </div>
      {query.isPending ? (
        <Busy />
      ) : query.isError ? (
        <>
          <ErrorBox error={query.error} retry={() => void query.refetch()} />
          {at && current}
        </>
      ) : (
        balance && (
          <>
            <div className="stock-reference split">
              <div className="row">
                <span className="stock-mode">{mode(balance.mode)}</span>
                <span>
                  Версия заказа {balance.revision} · Журнал {balance.ledger_revision}
                </span>
              </div>
              <div className="row">
                <time dateTime={balance.as_of}>
                  {moment(balance.as_of)} · {Intl.DateTimeFormat().resolvedOptions().timeZone}
                </time>
                {!balance.historical && (
                  <button
                    aria-label="Обновить остатки"
                    className="icon-btn"
                    disabled={query.isFetching}
                    onClick={() => void query.refetch()}
                  >
                    <RefreshCw />
                  </button>
                )}
              </div>
            </div>
            {balance.historical && (
              <p className="alert warning" role="status">
                Исторический срез. Здесь доступны только проведённые на этот момент события. Изменения
                отключены.
              </p>
            )}
            {active ? (
              <Lines
                balance={balance}
                onReturn={(lot, line) => open({ kind: 'return', balance, line, lot })}
              />
            ) : (
              <section className="panel stack">
                <h2>Сверка с полным заказом</h2>
                <p>
                  В этом режиме склад не проверяется. Для учёта партий и частичных счетов нужна оплата
                  по факту приёмки.
                </p>
                {!balance.historical && (
                  <p>
                    {canChange
                      ? 'Перед подключением склада сверьте обязательства и начальные остатки.'
                      : 'Сначала разберите действующие согласования. Нельзя обнулить обязательства сменой режима.'}
                  </p>
                )}
              </section>
            )}
            {balance.active_obligations.length > 0 && (
              <section className="panel stack">
                <h2>Действующие согласования</h2>
                {balance.active_obligations.map((o) => (
                  <div key={o.decision_id} className="split">
                    <Link to={'/invoices/' + o.invoice_id} className="link">
                      Счёт № {o.number ?? 'без номера'}
                    </Link>
                    <Link to={'/checks/' + o.check_id} className="link">
                      Исходная проверка
                    </Link>
                  </div>
                ))}
              </section>
            )}
            {active && canChange && (
              <button className="link" onClick={() => open({ kind: 'mode', balance })}>
                Отключить склад
              </button>
            )}
            {active && (
              <p className="muted note">
                Приёмки с датой без времени учитываются с начала дня в часовом поясе организации. Момент
                проведения показан в вашем часовом поясе.
              </p>
            )}
          </>
        )
      )}
      {dialog?.kind === 'receipt' && (
        <ReceiptImport balance={dialog.balance} onClose={refresh} onComplete={done} />
      )}
      {dialog?.kind === 'mode' && (
        <ModeForm balance={dialog.balance} onClose={refresh} onComplete={done} />
      )}
      {dialog?.kind === 'return' && (
        <ReturnForm
          lot={dialog.lot}
          line={dialog.line}
          balance={dialog.balance}
          onClose={refresh}
          onComplete={done}
        />
      )}
      {dialog?.kind === 'cutoff' && (
        <CutoffForm
          at={dialog.balance.as_of}
          onClose={() => open(undefined)}
          select={(value) => {
            open(undefined)
            setParams({ as_of: value })
          }}
        />
      )}
    </div>
  )
}
