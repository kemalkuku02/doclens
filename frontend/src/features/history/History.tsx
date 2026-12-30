import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, ArrowUpRight, History as HistoryIcon } from 'lucide-react'
import { api, type InvoiceView, type Types } from '../../api/client'
import { when, checkLabels, money, decisions } from '../../app/format'
import { Busy, ErrorBox, Modal } from '../../components/ui'
import { display, labels } from '../review/fields'
import '../review/Review.css'

const snapshots: Record<string, string> = {
  extracted: 'Прочитан документ',
  link_order: 'Изменена привязка заказа',
  confirm_field: 'Прочтение подтверждено',
  correct_field: 'Исправлено поле',
  recheck: 'Повторная сверка',
  historical_check: 'Сверка на дату',
  link_line: 'Изменено сопоставление строки',
  resolve_duplicate: 'Разобран возможный дубль',
}
const events: Record<string, string> = {
  ...snapshots,
  'job.retry': 'Обработка запущена повторно',
  'job.cancel': 'Запрошена отмена обработки',
  decide_check: 'Решение по счёту',
  reverse_decision: 'Решение отменено',
  allocation_review: 'Пересмотр после возврата',
  duplicate_linked: 'Связана копия счёта',
  invoice_replaced: 'Счёт заменён новой редакцией',
  'invoice.received': 'Счёт загружен',
}
export function History() {
  const { id = '' } = useParams()
  const [pair, setPair] = useState<[string, string]>()
  const q = useQuery({ queryKey: ['history', id], queryFn: () => api.history(id) })
  return (
    <div className="page stack history">
      <Link to={'/invoices/' + id} className="link">
        <ArrowLeft />К текущей версии
      </Link>
      <h1>История счёта</h1>
      {q.isPending ? (
        <Busy />
      ) : q.error ? (
        <ErrorBox error={q.error} retry={() => void q.refetch()} />
      ) : (
        <ol className="audit-list card">
          {q.data.items.map((event) => (
            <li key={event.id}>
              <HistoryIcon />
              <div>
                <small>
                  {when(event.created_at)} ·{' '}
                  {event.login === 'operator' ? 'Оператор' : (event.login ?? 'Система')}
                </small>
                <h2>
                  {event.details.decision === 'accepted'
                    ? 'Счёт согласован'
                    : event.details.decision === 'disputed'
                      ? 'Счёт оспорен'
                      : (events[event.command] ?? event.command)}
                </h2>
                {event.details.reason_by_finding && typeof event.details.reason_by_finding === 'object'
                  ? Object.entries(event.details.reason_by_finding).map(([id, reason]) => (
                      <p key={id}>{String(reason)}</p>
                    ))
                  : null}
                {typeof event.details.check_id === 'string' &&
                  typeof event.details.decision_version === 'number' && (
                    <a
                      className="link"
                      download
                      href={
                        '/api/v1/checks/' +
                        event.details.check_id +
                        '/export?decision_version=' +
                        event.details.decision_version +
                        '&format=xlsx'
                      }
                    >
                      Отчёт на момент решения
                    </a>
                  )}
                {event.command === 'allocation_review' && (
                  <p>
                    Возврат {String(event.details.return_number)} · {String(event.details.qty)} шт.
                  </p>
                )}
                {typeof event.details.ledger_revision === 'number' && (
                  <small>Журнал склада · запись {event.details.ledger_revision}</small>
                )}
                {typeof event.details.path === 'string' && (
                  <small>
                    {describe(event.details.path)} · {String(event.details.previous_value ?? '—')} →{' '}
                    {String(event.details.value ?? '—')}
                  </small>
                )}
                {typeof event.details.run_id === 'string' && (
                  <small>Запуск распознавания · {event.details.run_id.slice(0, 8)}</small>
                )}
                {typeof event.details.other_invoice_id === 'string' && (
                  <Link className="link" to={'/invoices/' + event.details.other_invoice_id}>
                    Связанный счёт
                  </Link>
                )}
                {event.reason && <p>{event.reason}</p>}
              </div>
              {event.before_ref && event.after_ref && snapshots[event.command] && (
                <button
                  className="button plain"
                  onClick={() => setPair([event.before_ref!, event.after_ref!])}
                >
                  Сравнить с предыдущей
                </button>
              )}
              {event.after_ref && snapshots[event.command] && (
                <Link className="link" to={'/checks/' + event.after_ref}>
                  Открыть снимок
                  <ArrowUpRight />
                </Link>
              )}
            </li>
          ))}
        </ol>
      )}
      {pair && <Compare pair={pair} close={() => setPair(undefined)} />}
    </div>
  )
}

function describe(path: string) {
  const parts = path.split('.')
  const field = parts.at(-1) ?? ''
  return (
    (parts[1] === 'lines' ? 'Строка ' + (Number(parts[2]) + 1) + ' · ' : '') + (labels[field] ?? field)
  )
}
function describeSnapshot(view: InvoiceView) {
  const check = view.check!
  const extractor = typeof view.extractor_version === 'string' ? view.extractor_version : '—'
  return new Map<string, string>([
    ['Время', when(check.as_of)],
    ['Правила', check.policy_version],
    ['Распознавание', extractor],
    ['Заказ', view.order ? '№ ' + view.order.number + ' · в. ' + view.order.version_no : 'Не выбран'],
    ['Проверка', checkLabels[check.check_status]],
    ['Решение', decisions[check.decision_status]],
    ['Вопросы', String(check.findings.length)],
    [
      'Разница',
      check.is_partial
        ? 'Частично проверено'
        : money(check.amounts?.total_delta, true, view.invoice?.currency),
    ],
  ])
}
function Compare({ pair, close }: { pair: [string, string]; close: () => void }) {
  const result = useQuery({
    queryKey: ['compare', ...pair],
    queryFn: () => Promise.all([api.getCheck(pair[0]), api.getCheck(pair[1])]),
  })
  return (
    <Modal title="Изменения проверки" wide onClose={close}>
      <div className="modal-body stack">
        {result.isPending ? (
          <Busy />
        ) : result.error ? (
          <ErrorBox error={result.error} retry={() => void result.refetch()} />
        ) : (
          <Versions before={result.data[0]} after={result.data[1]} />
        )}
      </div>
    </Modal>
  )
}
function Versions({ before, after }: { before: InvoiceView; after: InvoiceView }) {
  const old = describeSnapshot(before),
    current = describeSnapshot(after)
  const left = new Map(before.fields.map((f) => [f.id, f]))
  const right = new Map(after.fields.map((f) => [f.id, f]))
  const changes = Array.from(new Set([...left.keys(), ...right.keys()])).filter((id) => {
    const a = left.get(id),
      b = right.get(id)
    return a?.effective_value !== b?.effective_value || a?.verification !== b?.verification
  })
  function value(field: Types['Field'] | undefined, view: InvoiceView) {
    if (!field) return '—'
    return (
      <>
        {display(field.field_type, field.effective_value, view.invoice?.currency)}
        {field.verification !== 'unreviewed' && (
          <small>{field.verification === 'confirmed' ? 'Подтверждено' : 'Исправлено'}</small>
        )}
      </>
    )
  }
  return (
    <div className="table-scroll" tabIndex={0} role="region" aria-label="Изменения реквизитов и строк">
      <table aria-label="Сравнение версий">
        <thead>
          <tr>
            <th>Показатель</th>
            <th>Было · в. {before.revision}</th>
            <th>Стало · в. {after.revision}</th>
          </tr>
        </thead>
        <tbody>
          {Array.from(old).map(([label, v]) => (
            <tr key={label}>
              <td>{label}</td>
              <td>{v}</td>
              <td>{current.get(label)}</td>
            </tr>
          ))}
          {changes.map((id) => (
            <tr key={id}>
              <td>{describe((right.get(id) ?? left.get(id))!.path)}</td>
              <td>{value(left.get(id), before)}</td>
              <td>{value(right.get(id), after)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
