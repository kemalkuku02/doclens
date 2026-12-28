import { useState } from 'react'
import { ListChecks, ChevronRight } from 'lucide-react'
import type { InvoiceView, Types } from '../../api/client'
import { money } from '../../app/format'
import { Modal } from '../../components/ui'
import { fieldLabel, display } from './fields'
import './ReviewQueue.css'

type Item = Types['ReviewItem']
export function ReviewQueue({ data, select }: { data: InvoiceView; select: (entry: Item) => void }) {
  const [open, toggle] = useState(false)
  const [budget, setBudget] = useState(20)
  const queue = data.review_queue
  if (!queue || data.check?.decision_status === 'accepted' || data.closed_as) return null
  const allowed = Math.min(queue.budget, budget)
  const count = Math.ceil((queue.eligible * allowed) / 100)
  const fields = new Map((open ? data.fields : []).map((f) => [f.id, f]))
  const item = (q: Item) => {
    const field = q.field_id ? fields.get(q.field_id) : undefined
    const parts = q.path.split('.')
    const index = parts[1] === 'lines' ? Number(parts[2]) + 1 : null
    return (
      <li key={q.finding_id || q.field_id}>
        <button
          className="queue-item"
          onClick={() => {
            toggle(false)
            select(q)
          }}
        >
          <span>
            <strong>
              {index != null
                ? (parts[0] === 'order' ? 'Заказ · ' : '') + 'Строка ' + index + ' · '
                : ''}
              {field ? fieldLabel(field) : 'Проверка данных'}
            </strong>
            {field && (
              <span> · {display(field.field_type, field.effective_value, data.invoice?.currency)}</span>
            )}
            <span className="queue-reason">
              {q.reason}
              {q.page_no ? ' · стр. ' + q.page_no : ''}
            </span>
          </span>
          {q.total_delta != null && (
            <strong className="queue-delta">
              {money(q.total_delta, true, data.invoice?.currency)}
            </strong>
          )}
          <ChevronRight />
        </button>
      </li>
    )
  }
  return (
    <>
      <button
        className="link queue-button"
        aria-label="Очередь проверки"
        title="Очередь проверки"
        onClick={() => toggle(true)}
      >
        <ListChecks />
        <span>Очередь</span>
      </button>
      {open && (
        <Modal title="Очередь проверки" onClose={() => toggle(false)}>
          <div className="modal-body stack queue-modal">
            <section aria-label="Обязательно проверить">
              <h3>Обязательно проверить · {queue.mandatory.length}</h3>
              <p>Открытые вопросы остаются в списке при любом объёме выборки.</p>
              {!!queue.mandatory.length && <ol>{queue.mandatory.map(item)}</ol>}
            </section>
            <section aria-label="Выборочная проверка">
              <label className="control">
                Дополнительно проверить
                <select value={allowed} onChange={(event) => setBudget(Number(event.target.value))}>
                  {[0, 10, 20]
                    .filter((n) => n <= queue.budget)
                    .map((n) => (
                      <option key={n} value={n}>
                        {n}% · {Math.ceil((queue.eligible * n) / 100)} из {queue.eligible} полей
                      </option>
                    ))}
                </select>
              </label>
              {count ? (
                <>
                  <p>Сначала мелкий текст и поля с меньшей уверенностью распознавания.</p>
                  <ol>{queue.additional.slice(0, count).map(item)}</ol>
                </>
              ) : (
                <p>Дополнительных полей нет</p>
              )}
            </section>
          </div>
        </Modal>
      )}
    </>
  )
}
