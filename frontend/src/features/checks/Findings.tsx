import {
  AlertTriangle,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  ClipboardList,
  Info,
} from 'lucide-react'
import { useState } from 'react'
import { AllocationPanel, type StockActions } from './AllocationPanel'
import { ReviewQueue } from '../review/ReviewQueue'
import { ResolveDialog } from '../review/ResolveDialog'
import type { Field, Finding, InvoiceView } from '../../api/client'
import { money, when } from '../../app/format'
import { fieldLabel, display } from '../review/fields'
import { FieldEditor, type Save } from '../review/FieldEditor'

export function Findings({
  data,
  selected,
  issue,
  index,
  choose,
  source,
  save,
  readOnly,
  openOrder,
  pickQueueField,
  stockActions,
}: {
  stockActions?: StockActions
  data: InvoiceView
  selected?: Field
  issue?: Finding
  index: number
  choose: (n: number) => void
  source: (page: number) => void
  save: Save
  readOnly: boolean
  openOrder: () => void
  pickQueueField: (id: string) => void
}) {
  const [dialog, open] = useState<{ data: InvoiceView; lineId?: string }>()
  const check = data.check!
  const decision = data.decisions?.at(-1)
  const agreed = check.decision_status === 'accepted'
  const count = check.findings.length
  const line = data.invoice?.lines.find((l) => l.line_id === selected?.line_id)
  const pair = check.pairs.find((p) => p.line_id === line?.line_id)
  const order = data.order?.lines.find((l) => l.line_id === pair?.order_line_id)
  const unit = selected?.field_type
  const currency = data.invoice?.currency
  const problem = issue?.blocking
  const price = issue?.code === 'PRICE_MISMATCH'
  const compare = unit === 'price' && order && pair
  const none = issue?.code === 'ORDER_NOT_SELECTED'
  return (
    <section className="card finding-panel" aria-label="Проверка данных">
      <header className="finding-nav">
        <h2>Проверка</h2>
        <ReviewQueue
          data={data}
          select={(q) => {
            if (q.finding_id) choose(check.findings.findIndex((f) => f.id === q.finding_id))
            else if (q.field_id) pickQueueField(q.field_id)
          }}
        />
        {count ? (
          <div className="question-count">
            {index < 0 ? (
              <button className="link" onClick={() => choose(0)}>
                К вопросам ({count})
              </button>
            ) : (
              <span>
                Вопрос {index + 1} из {count}
              </span>
            )}
            <button
              className="icon-btn"
              disabled={index <= 0}
              onClick={() => choose(index - 1)}
              aria-label="Предыдущий вопрос"
            >
              <ChevronLeft />
            </button>
            <button
              className="icon-btn"
              disabled={index >= count - 1}
              onClick={() => choose(index + 1)}
              aria-label="Следующий вопрос"
            >
              <ChevronRight />
            </button>
          </div>
        ) : data.stock_warnings?.length || check.freshness === 'stale' ? (
          <span className="badge blocked">
            <AlertTriangle />
            {data.stock_warnings?.length ? 'Нужен пересмотр' : 'Сверка устарела'}
          </span>
        ) : (
          <span className="badge matched">
            <CheckCircle2 />
            Нет расхождений
          </span>
        )}
      </header>
      <div className="finding-content">
        {decision && decision.decision !== 'reversed' && (
          <div className="decision-note">
            <strong>{agreed ? 'Согласовано' : 'Оспорено'}</strong>
            <small>
              {decision.login === 'operator' ? 'Оператор' : decision.login} ·{' '}
              {when(decision.created_at)}
            </small>
            {decision.reason && <p>{decision.reason}</p>}
            {issue && decision.reason_by_finding[issue.id] && (
              <p>{decision.reason_by_finding[issue.id]}</p>
            )}
          </div>
        )}
        {check.mode === 'three_way' && data.inventory && (
          <AllocationPanel
            data={data}
            lineId={selected?.line_id ?? issue?.line_id}
            orderLineId={issue?.order_line_id}
            actions={stockActions}
          />
        )}
        {issue &&
          !(
            check.mode === 'three_way' &&
            ['RECEIPT_QTY_SHORT', 'RECEIPT_MISSING', 'ORDER_QTY_EXCEEDED'].includes(issue.code)
          ) && (
            <div
              className={
                'issue-title ' + (problem ? 'issue-block' : none ? 'issue-info' : 'issue-diff')
              }
            >
              {problem || !none ? <AlertTriangle /> : <Info />}
              <div>
                <strong>
                  {none && check.check_status === 'not_run'
                    ? 'Арифметика проверена. Сверка с заказом не выполнена'
                    : issue.code === 'OCR_UNCERTAIN' && unit === 'price'
                      ? 'Проверьте цену в оригинале'
                      : issue.explanation}
                </strong>
                {none && !readOnly && (
                  <button className="link" onClick={openOrder}>
                    <ClipboardList />
                    Выбрать заказ
                  </button>
                )}
                {price &&
                  check.decision_status === 'pending' &&
                  selected?.verification === 'confirmed' && (
                    <small>Изменение цены ещё не согласовано</small>
                  )}
              </div>
            </div>
          )}
        {!readOnly &&
          issue?.code === 'POSSIBLE_DUPLICATE' &&
          data.allowed_actions.includes('resolve_duplicate') && (
            <button className="button" onClick={() => open({ data })}>
              Сравнить версии
            </button>
          )}
        {!readOnly &&
          selected?.line_id &&
          data.allowed_actions.includes('link_line') &&
          ((issue && ['SKU_AMBIGUOUS', 'SKU_NOT_FOUND'].includes(issue.code)) ||
            (unit === 'sku' && data.manual_links?.[selected.line_id])) && (
            <button className="button" onClick={() => open({ data, lineId: selected.line_id! })}>
              {data.manual_links?.[selected.line_id] ? 'Изменить ручную связь' : 'Сопоставить вручную'}
            </button>
          )}
        {dialog && (
          <ResolveDialog
            data={dialog.data}
            lineId={dialog.lineId}
            close={() => open(undefined)}
            save={(updated, message) => {
              save(updated, message)
              choose(-1)
            }}
          />
        )}
        {data.diagnostics.map((p) => (
          <p className="note" key={p}>
            {p}
          </p>
        ))}
        {selected ? (
          <div className="chosen-field">
            <div className="chosen-heading">
              <h3 tabIndex={-1} id="field-heading">
                {fieldLabel(selected)}
              </h3>
              {line && (
                <span>
                  {line.sku} · {line.name}
                </span>
              )}
            </div>
            {compare ? (
              <div className="comparison">
                <div>
                  <small>Заказ · за {line?.unit}</small>
                  <strong>{money(order.price, false, currency)}</strong>
                </div>
                <div>
                  <small>Счёт · за {line?.unit}</small>
                  <strong>{money(line?.price, false, currency)}</strong>
                </div>
                <div className={pair.amounts.price_delta !== '0.00' ? 'delta' : ''}>
                  <small>
                    Разница · {pair.covered} {line?.unit}
                  </small>
                  <strong>{money(pair.amounts.price_delta, true, currency)}</strong>
                </div>
              </div>
            ) : (
              issue &&
              (issue.expected != null || issue.actual != null) && (
                <div className="comparison">
                  <div>
                    <small>Ожидалось</small>
                    <strong>{display(unit ?? '', issue.expected, currency)}</strong>
                  </div>
                  <div>
                    <small>В документе</small>
                    <strong>{display(unit ?? '', issue.actual, currency)}</strong>
                  </div>
                </div>
              )
            )}
            <FieldEditor
              key={selected.id}
              data={data}
              field={selected}
              onSource={source}
              save={save}
              readOnly={readOnly || selected.field_type === 'fragment'}
            />
          </div>
        ) : (
          !issue && (
            <div className="empty-small">
              <CheckCircle2 />
              <h3>Выберите поле на странице или в таблице</h3>
            </div>
          )
        )}
        {!selected && issue && issue.order_line_id && (
          <p>
            Позиция заказа · {data.order?.lines.find((l) => l.line_id === issue.order_line_id)?.name}
          </p>
        )}
        {check.is_partial && <p className="note">Частично проверено. Общая разница не рассчитана.</p>}
      </div>
    </section>
  )
}
