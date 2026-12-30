import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { Check, ClipboardCopy, FilePenLine, Undo2 } from 'lucide-react'
import { api, ApiError, type InvoiceView, type Finding } from '../../api/client'
import { decisions, money, when, checkLabels } from '../../app/format'
import { Busy, ErrorBox, Modal } from '../../components/ui'
import type { Save } from '../review/FieldEditor'
import { DecisionPlan } from './AllocationPanel'
import './DecisionDialog.css'

const canAccept = (v: InvoiceView) =>
  v.allowed_actions.some((a) => a === 'accept' || a === 'accept_with_reason')
const canDecide = (v: InvoiceView) => canAccept(v) || v.allowed_actions.includes('dispute')

export function DecisionControls({
  data,
  save,
  snapshot,
  busy,
}: {
  data: InvoiceView
  save: Save
  snapshot: boolean
  busy: boolean
}) {
  const [dialog, open] = useState<InvoiceView>()
  const [draft, setDraft] = useState(false)
  const reverse = data.allowed_actions.includes('reverse')
  return (
    <>
      {data.allowed_actions.includes('draft') && (
        <button
          className="button plain draft-btn"
          disabled={busy}
          onClick={() => setDraft(true)}
          aria-label="Черновик письма"
          title="Черновик письма"
        >
          <FilePenLine />
          <span>Черновик</span>
        </button>
      )}
      {!snapshot && (reverse || canDecide(data)) && (
        <button
          className={reverse ? 'button' : 'button primary'}
          disabled={busy}
          onClick={() => open(data)}
        >
          {reverse ? (
            <>
              <Undo2 />
              Отменить решение
            </>
          ) : canAccept(data) ? (
            'Принять решение'
          ) : (
            'Оспорить счёт'
          )}
        </button>
      )}
      {dialog && <DecisionDialog initial={dialog} save={save} close={() => open(undefined)} />}
      {draft && <DraftDialog id={data.check!.id} close={() => setDraft(false)} />}
    </>
  )
}
function Summary({ data }: { data: InvoiceView }) {
  const c = data.check!
  const currency = data.invoice?.currency
  return (
    <section className="decision-summary" aria-label="Данные проверки">
      <strong>
        Счёт № {data.invoice?.number ?? '—'} · версия {data.revision}
      </strong>
      <div>
        {data.order ? 'Заказ № ' + data.order.number + ' · в. ' + data.order.version_no : 'Без заказа'}
      </div>
      <div>
        {checkLabels[c.check_status]} · {decisions[c.decision_status]}
      </div>
      <div>{c.mode === 'two_way' ? 'Склад не проверялся' : 'Сверка с приёмками'}</div>
      <div className="decision-amount">
        <span>По счёту</span>
        <strong>{money(data.invoice?.total, false, currency)}</strong>
      </div>
      <div className="decision-amount">
        <span>Сумма к проверке</span>
        <strong>
          {c.is_partial ? 'Сверка неполная' : money(c.amounts?.total_delta, true, currency)}
        </strong>
      </div>
      {c.positive && c.negative && c.positive !== '0.00' && c.negative !== '0.00' && (
        <div>
          Рост {money(c.positive, true, currency)} · снижение {money(c.negative, true, currency)}
        </div>
      )}
      <DecisionPlan data={data} reverse={data.allowed_actions.includes('reverse')} />
      {c.skipped.length > 0 && (
        <details>
          <summary>Пропущенные проверки ({c.skipped.length})</summary>
          <ul>
            {c.skipped.map((s, i) => (
              <li key={i}>
                {s.path} · {s.reason}
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  )
}

function Notes({ data, issue }: { data: InvoiceView; issue: Finding }) {
  const line = data.invoice?.lines.find((l) => l.line_id === issue.line_id)
  const position = data.invoice?.lines.indexOf(line!) ?? -1
  const currency = data.invoice?.currency
  return (
    <div>
      <strong>
        {position >= 0 ? 'Строка ' + (position + 1) + ' · ' + (line?.sku ?? '') + ' · ' : ''}
        {issue.explanation}
      </strong>
      {issue.code === 'PRICE_MISMATCH' && (
        <p>
          Заказ {money(String(issue.expected), false, currency)} · счёт{' '}
          {money(String(issue.actual), false, currency)}
        </p>
      )}
      {issue.total_delta != null && <p>По строке {money(issue.total_delta, true, currency)}</p>}
    </div>
  )
}

function DecisionDialog({
  initial,
  close,
  save,
}: {
  initial: InvoiceView
  close: () => void
  save: Save
}) {
  const [data, replace] = useState(initial)
  const [action, choose] = useState<'accepted' | 'disputed' | 'reversed'>(
    initial.allowed_actions.includes('reverse')
      ? 'reversed'
      : canAccept(initial)
        ? 'accepted'
        : 'disputed',
  )
  const [reason, write] = useState('')
  const [reasons, setReasons] = useState<Record<string, string>>({})
  const [archived, archive] = useState<string[]>([])
  const [confirmDiscard, discard] = useState(false)
  const [conflict, setConflict] = useState(false)
  const check = data.check!
  const previous = data.decisions?.at(-1)
  const reverse = action === 'reversed'
  const accept = action === 'accepted'
  const valid = accept ? check.findings.every((f) => reasons[f.id]?.trim()) : !!reason.trim()
  const notes = [reason, ...Object.values(reasons)].filter((t) => t.trim())
  const latest = useMutation({ mutationFn: () => api.getInvoice(data.invoice_id) })
  const ledger =
    check.mode === 'three_way'
      ? {
          expected_ledger_revision: reverse
            ? data.current_ledger_revision
            : check.input_versions?.ledger_revision,
        }
      : {}
  const submit = useMutation({
    mutationFn: () =>
      reverse
        ? api.reverse(data, { decision_id: previous!.id, reason: reason.trim(), ...ledger })
        : api.decide(data, {
            ...ledger,
            check_id: check.id,
            decision: accept ? 'accepted' : 'disputed',
            ...(accept
              ? {
                  reason_by_finding: Object.fromEntries(
                    check.findings.map((f) => [f.id, reasons[f.id]!.trim()]),
                  ),
                }
              : { reason: reason.trim() }),
          }),
    onSuccess: (updated) => {
      save(updated, reverse ? 'Решение отменено.' : accept ? 'Счёт согласован.' : 'Счёт оспорен.')
      close()
    },
    onError: (e) => {
      if (e instanceof ApiError && e.status === 409) setConflict(true)
    },
  })
  const refresh = useMutation({
    mutationFn: (view: InvoiceView) => api.recheck(view),
    onSuccess: reRead,
  })
  const locked = submit.isPending || latest.isPending || refresh.isPending
  const warning = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (conflict) warning.current?.focus()
  }, [conflict, latest.data])
  const cancel = () => {
    if (notes.length || archived.length) discard(true)
    else close()
  }
  function reRead(updated: InvoiceView) {
    save(updated, 'Счёт обновлён. Проверьте изменения.')
    const canReverse =
      reverse &&
      updated.allowed_actions.includes('reverse') &&
      previous?.id === updated.decisions?.at(-1)?.id
    if (!canDecide(updated) && !canReverse) {
      if (notes.length || archived.length) discard(true)
      else close()
      return
    }
    archive([...archived, ...notes])
    setReasons({})
    write('')
    choose(canReverse ? 'reversed' : canAccept(updated) ? 'accepted' : 'disputed')
    replace(updated)
    latest.reset()
    submit.reset()
    setConflict(false)
  }
  return (
    <Modal
      title={reverse ? 'Отмена решения' : 'Решение по счёту'}
      locked={locked}
      onClose={confirmDiscard ? () => discard(false) : cancel}
    >
      {confirmDiscard ? (
        <Discard cancel={() => discard(false)} close={close} />
      ) : (
        <>
          <div className="modal-body stack decision-body">
            <Summary data={data} />
            {archived.length > 0 && (
              <details open>
                <summary>Текст из предыдущей версии</summary>
                {archived.map((n, i) => (
                  <p key={i}>{n}</p>
                ))}
              </details>
            )}
            {!reverse && canAccept(data) && data.allowed_actions.includes('dispute') && (
              <div className="tabs decision-tabs" role="group" aria-label="Выберите решение">
                <button aria-pressed={accept} onClick={() => choose('accepted')} disabled={locked}>
                  Согласовать
                </button>
                <button aria-pressed={!accept} onClick={() => choose('disputed')} disabled={locked}>
                  Оспорить
                </button>
              </div>
            )}
            {check.mode === 'three_way' && !conflict && (
              <p className="note">
                {reverse
                  ? previous?.allocations?.length
                    ? 'Сторно вернёт количество в те же партии.'
                    : 'Отмена спора не изменит остатки.'
                  : accept
                    ? 'После согласования количество по плану будет занято.'
                    : 'Спор сохранится без изменения остатков.'}
              </p>
            )}
            {reverse && previous && (
              <div>
                <h3>
                  {previous.decision === 'accepted' ? 'Согласование' : 'Спор'} ·{' '}
                  {when(previous.created_at)}
                </h3>
                <p>{previous.reason}</p>
                <p>После отмены потребуется новое решение. Предыдущее останется в истории.</p>
              </div>
            )}
            {check.findings.map((f, i) => (
              <section className="decision-question" key={f.id}>
                <Notes data={data} issue={f} />
                {reverse && previous?.reason_by_finding[f.id] && (
                  <p>{previous.reason_by_finding[f.id]}</p>
                )}
                {accept && (
                  <label className="control">
                    Основание по вопросу {i + 1}
                    <textarea
                      maxLength={1000}
                      rows={2}
                      disabled={locked}
                      value={reasons[f.id] ?? ''}
                      onChange={(e) => setReasons({ ...reasons, [f.id]: e.target.value })}
                      required
                    />
                  </label>
                )}
              </section>
            ))}
            {!accept && (
              <label className="control">
                {reverse ? 'Причина отмены' : 'Причина спора'}
                <textarea
                  maxLength={1000}
                  rows={3}
                  disabled={locked}
                  value={reason}
                  onChange={(e) => write(e.target.value)}
                  required
                />
              </label>
            )}
            {accept && (
              <p className="note">Согласование сохранится в DocLens. Платёж не выполняется.</p>
            )}
            {conflict ? (
              <div role="alert" ref={warning} tabIndex={-1} className="decision-conflict">
                <h3>Есть новая версия</h3>
                <p>
                  {submit.error instanceof ApiError && submit.error.code === 'STALE_ALLOCATION'
                    ? 'Остатки изменились. Движение не записано. Проверьте счёт и остатки заново.'
                    : 'Проверьте изменения перед новым решением.'}
                </p>
                {latest.data?.check?.stock_changed &&
                latest.data.allowed_actions.includes('recheck') &&
                !reverse ? (
                  <>
                    <p>
                      <strong>
                        План устарел · журнал {latest.data.check.input_versions?.ledger_revision} →{' '}
                        {latest.data.current_ledger_revision}
                      </strong>
                    </p>
                    <p>Проверьте новый расчёт. Для согласования потребуется отдельное подтверждение.</p>
                    <button
                      className="button"
                      disabled={locked}
                      onClick={() => refresh.mutate(latest.data!)}
                    >
                      Пересчитать по текущим остаткам
                    </button>
                    <ErrorBox error={refresh.error} />
                  </>
                ) : latest.data ? (
                  <>
                    <Summary data={latest.data} />
                    {latest.data.check?.findings.map((f) => (
                      <Notes key={f.id} data={latest.data!} issue={f} />
                    ))}
                    <button className="button" disabled={locked} onClick={() => reRead(latest.data!)}>
                      {canDecide(latest.data)
                        ? 'Перечитать и проверить заново'
                        : 'Открыть актуальную версию'}
                    </button>
                  </>
                ) : (
                  <button className="button" onClick={() => latest.mutate()} disabled={locked}>
                    Сравнить версии
                  </button>
                )}
                <ErrorBox error={latest.error} />
              </div>
            ) : (
              <ErrorBox error={submit.error} />
            )}
          </div>
          <footer className="modal-actions">
            <button className="button" onClick={cancel} disabled={locked}>
              Назад
            </button>
            <button
              className="button primary"
              disabled={!valid || locked || conflict}
              onClick={() => submit.mutate()}
            >
              {submit.isPending
                ? 'Сохраняем…'
                : reverse
                  ? 'Подтвердить отмену'
                  : accept
                    ? 'Подтвердить согласование'
                    : 'Подтвердить спор'}
            </button>
          </footer>
        </>
      )}
    </Modal>
  )
}

function Discard({ cancel, close }: { cancel: () => void; close: () => void }) {
  return (
    <>
      <p className="modal-body">Закрыть без сохранения? Введённый текст будет потерян.</p>
      <div className="modal-actions">
        <button className="button" onClick={close}>
          Удалить текст
        </button>
        <button className="button primary" onClick={cancel}>
          Продолжить ввод
        </button>
      </div>
    </>
  )
}

function DraftDialog({ id, close }: { id: string; close: () => void }) {
  const [edit, write] = useState<string>()
  const [copied, mark] = useState('')
  const [discard, confirm] = useState(false)
  const draft = useQuery({
    queryKey: ['draft', id],
    queryFn: () => api.draft(id),
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
  })
  const text = edit ?? draft.data?.text ?? ''
  function cancel() {
    if (edit !== undefined && text !== draft.data?.text) confirm(true)
    else close()
  }
  async function copy() {
    try {
      await navigator.clipboard.writeText(text)
      mark('Текст скопирован')
    } catch {
      mark('Буфер обмена недоступен. Выделите текст и скопируйте вручную.')
    }
  }
  return (
    <Modal title="Черновик письма" onClose={discard ? () => confirm(false) : cancel}>
      {discard ? (
        <Discard cancel={() => confirm(false)} close={close} />
      ) : (
        <>
          <div className="modal-body stack">
            <p>
              Сверьте цифры с оригиналом и отредактируйте текст перед копированием. DocLens не
              отправляет письма.
            </p>
            {draft.isPending ? (
              <Busy />
            ) : draft.error ? (
              <ErrorBox error={draft.error} retry={() => void draft.refetch()} />
            ) : (
              <label className="control">
                Текст уточнения
                <textarea
                  rows={11}
                  value={text}
                  onChange={(e) => {
                    write(e.target.value)
                    mark('')
                  }}
                />
              </label>
            )}
            {copied && <span role="status">{copied}</span>}
          </div>
          <footer className="modal-actions">
            <button className="button" onClick={cancel}>
              Назад
            </button>
            <button className="button primary" onClick={() => void copy()} disabled={!text.trim()}>
              {copied === 'Текст скопирован' ? <Check /> : <ClipboardCopy />}Скопировать текст
            </button>
          </footer>
        </>
      )}
    </Modal>
  )
}
