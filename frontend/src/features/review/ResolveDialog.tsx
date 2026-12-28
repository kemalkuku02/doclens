import { useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowUpRight, Check } from 'lucide-react'
import { api, type InvoiceView, type Types } from '../../api/client'
import { day, decisions, money } from '../../app/format'
import { ErrorBox, Modal } from '../../components/ui'
import type { Save } from './FieldEditor'

type Props = { data: InvoiceView; lineId?: string; close: () => void; save: Save }

function Summary({
  name,
  version,
  invoice,
  filename,
}: {
  name: string
  version: number
  invoice: Types['Invoice'] | Types['DuplicateCandidate']
  filename: string
}) {
  return (
    <section className="version-facts">
      <small>
        {name} · редакция {version}
      </small>
      <strong>
        № {invoice.number} от {day(invoice.date)}
      </strong>
      <span>
        {invoice.supplier_name} · ИНН {invoice.supplier_inn ?? '—'}
      </span>
      <b>{money(invoice.total, false, invoice.currency)}</b>
      <small>{filename}</small>
    </section>
  )
}

export function ResolveDialog({ data, lineId, save, close }: Props) {
  const [partner, setPartner] = useState(0)
  const [action, choose] = useState<'link' | 'replace'>()
  const [row, setRow] = useState<string | null>()
  const [reason, write] = useState('')
  const [confirmed, confirm] = useState(false)
  const [q, filter] = useState('')
  const [error, setError] = useState<unknown>()
  const [busy, setBusy] = useState(false)
  const lock = useRef(false)
  const invoice = data.invoice!
  const candidate = data.duplicates?.[partner]
  const order = data.order
  const source = invoice.lines.find((l) => l.line_id === lineId)
  const current = lineId ? data.manual_links?.[lineId] : null
  const ready = !!(
    confirmed &&
    reason.trim() &&
    (lineId ? row !== undefined && row !== current : action && candidate)
  )
  const used = new Set([
    ...Object.values(data.manual_links ?? {}),
    ...(data.check?.pairs ?? []).map((p) => p.order_line_id),
  ])
  const choices = order?.lines.filter((l) =>
    [l.sku, l.name, l.source_row].join(' ').toLowerCase().includes(q.trim().toLowerCase()),
  )
  function reset() {
    confirm(false)
    setError(undefined)
  }
  async function submit() {
    if (lock.current || !ready) return
    lock.current = true
    setBusy(true)
    try {
      const payload = { reason: reason.trim(), confirmed }
      const updated =
        lineId && order && row !== undefined
          ? await api.linkLine(data, lineId, {
              ...payload,
              order_version_id: order.version_id,
              order_line_id: row,
            })
          : await api.resolveDuplicate(data, {
              ...payload,
              action: action!,
              other_invoice_id: candidate!.invoice_id,
              other_revision: candidate!.revision,
            })
      save(
        updated,
        lineId
          ? row
            ? 'Строки сопоставлены. Сверка пересчитана.'
            : 'Ручная связь снята.'
          : action === 'link'
            ? 'Дубль связан с исходным счётом.'
            : 'Сохранена новая редакция счёта.',
      )
      close()
    } catch (e) {
      setError(e)
    } finally {
      lock.current = false
      setBusy(false)
    }
  }
  return (
    <Modal
      locked={busy}
      onClose={close}
      title={lineId ? 'Сопоставление позиции' : 'Сравнение версий'}
      wide
    >
      <div className="modal-body stack">
        {candidate && !lineId && (
          <>
            {(data.duplicates?.length ?? 0) > 1 && (
              <label className="control">
                Сравнить с записью
                <select
                  value={partner}
                  disabled={busy}
                  onChange={(e) => {
                    setPartner(+e.target.value)
                    choose(undefined)
                    reset()
                  }}
                >
                  {data.duplicates!.map((c, i) => (
                    <option key={c.invoice_id} value={i}>
                      {c.filename} · {day(c.date)} · {money(c.total)}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <p>
              {candidate.reasons.includes('order')
                ? 'Оба счёта предъявлены к одному полному заказу.'
                : 'Совпадают поставщик, номер и дата счёта.'}{' '}
              Сравните файлы, суммы и реквизиты.
            </p>
            <div className="versions-grid">
              <Summary
                invoice={candidate}
                filename={candidate.filename}
                version={candidate.edition}
                name="В системе"
              />
              <Summary
                invoice={invoice}
                filename={data.filename}
                version={data.edition ?? 1}
                name="На проверке"
              />
            </div>
            <div className="split">
              <Link
                className="link"
                target="_blank"
                rel="noopener"
                to={'/invoices/' + candidate.invoice_id}
              >
                Открыть исходный счёт <ArrowUpRight />
              </Link>
              <span className="note">
                {decisions[candidate.decision_status]} · версия {candidate.revision}
              </span>
            </div>
            <div className="choice-list">
              <label className="order-choice">
                <input
                  type="radio"
                  name="action"
                  disabled={busy}
                  checked={action === 'link'}
                  onChange={() => {
                    choose('link')
                    reset()
                  }}
                />
                <span>Связать как копию. Действующим останется исходный счёт.</span>
              </label>
              {candidate.decision_status !== 'accepted' && data.duplicates?.length === 1 ? (
                <label className="order-choice">
                  <input
                    type="radio"
                    name="action"
                    disabled={busy}
                    checked={action === 'replace'}
                    onChange={() => {
                      choose('replace')
                      reset()
                    }}
                  />
                  <span>Заменить исходный счёт этой редакцией. Предыдущая останется в истории.</span>
                </label>
              ) : (
                <p className="note">
                  Замену можно оформить после разбора остальных дублей и действующего решения.
                </p>
              )}
            </div>
            <p className="note">
              Если реквизиты прочитаны неверно, закройте окно и исправьте их по оригиналу.
            </p>
          </>
        )}
        {lineId && source && order && (
          <>
            <div className="version-facts">
              <small>Позиция в счёте № {invoice.number}</small>
              <strong>
                {source.sku} · {source.name}
              </strong>
              <span>
                {source.qty} {source.unit} × {money(source.price)}
              </span>
            </div>
            <b>
              Строка заказа № {order.number} · версия {order.version_no}
            </b>
            {order.lines.length > 6 && (
              <input
                className="resolution-filter"
                type="search"
                aria-label="Найти строку заказа"
                placeholder="Артикул, название или номер строки"
                value={q}
                onChange={(e) => {
                  filter(e.target.value)
                  setRow(undefined)
                  reset()
                }}
              />
            )}
            <div className="choice-list resolution-lines">
              {current && (
                <label className="order-choice">
                  <input
                    type="radio"
                    name="pair"
                    checked={row === null}
                    disabled={busy}
                    onChange={() => {
                      setRow(null)
                      reset()
                    }}
                  />
                  Снять ручную связь
                </label>
              )}
              {choices?.map((l) => {
                const id = l.line_id!
                const locked = used.has(id)
                const incompatible = source.unit !== l.unit || source.vat_rate !== l.vat_rate
                return (
                  <label className="order-choice" key={id}>
                    <input
                      type="radio"
                      name="pair"
                      disabled={busy || locked || incompatible}
                      checked={row === id}
                      onChange={() => {
                        setRow(id)
                        reset()
                      }}
                    />
                    <span>
                      <b>{l.sku}</b> · {l.name}
                      <small>
                        Строка Excel {l.source_row ?? '—'}
                        {current === id
                          ? ' · текущая связь'
                          : locked
                            ? ' · уже связана'
                            : incompatible
                              ? ' · проверьте единицу и НДС'
                              : ''}
                      </small>
                    </span>
                    <span className="right">
                      {l.qty} {l.unit} × {money(l.price)}
                    </span>
                  </label>
                )
              })}
              {!choices?.length && <p>Строк по запросу нет.</p>}
            </div>
            <p className="note">
              Сверьте назначение и единицы товара. Разницы в цене и количестве сохранятся отдельными
              вопросами.
            </p>
          </>
        )}
        <label className="control">
          Основание
          <textarea
            value={reason}
            onChange={(e) => write(e.target.value)}
            maxLength={1000}
            disabled={busy}
            rows={2}
          />
        </label>
        <label className="confirm-resolution">
          <input
            type="checkbox"
            checked={confirmed}
            disabled={busy}
            onChange={(e) => confirm(e.target.checked)}
          />
          Сверено с оригиналом, выбор подтверждаю
        </label>
        <ErrorBox error={error} />
      </div>
      <footer className="modal-actions">
        <button className="button plain" disabled={busy} onClick={close}>
          Отмена
        </button>
        <button className="button primary" disabled={busy || !ready} onClick={submit}>
          <Check />
          Сохранить выбор
        </button>
      </footer>
    </Modal>
  )
}
