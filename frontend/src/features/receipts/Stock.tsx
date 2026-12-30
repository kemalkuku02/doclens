import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { ArrowLeft, CalendarClock, FileSpreadsheet, RefreshCw, Warehouse } from 'lucide-react'
import { api, type Types } from '../../api/client'
import { useWorkspace } from '../../app/context'
import { mode } from '../../app/format'
import { Busy, ErrorBox } from '../../components/ui'
import { ReceiptImport } from './ReceiptImport'
import { CutoffForm, ModeForm, ReturnForm } from './StockForms'
import { BalanceLines, moment } from './Balance'

type Balance = Types['Balance']
type Line = Types['StockLine']
type Lot = Types['Lot']
type Dialog =
  | { kind: 'receipt' | 'mode' | 'cutoff'; balance: Balance }
  | { kind: 'return'; balance: Balance; lot: Lot; line: Line }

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
    for (const key of ['inbox', 'history', 'check']) void cache.invalidateQueries({ queryKey: [key] })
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
              <BalanceLines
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
