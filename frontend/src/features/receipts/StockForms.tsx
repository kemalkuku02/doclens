import { useState } from 'react'
import './Stock.css'
import { api, type Types } from '../../api/client'
import { ErrorBox, Modal } from '../../components/ui'
import { receiptTime, when } from '../../app/format'
import { useStockCommand, type StockProps } from './useStockCommand'

export function ReturnForm({
  balance,
  lot,
  line,
  onComplete,
  onClose,
}: StockProps & { lot: Types['Lot']; line: Types['StockLine'] }) {
  const [number, setNumber] = useState('')
  const [qty, setQty] = useState('')
  const [reason, setReason] = useState('')
  const [at, setAt] = useState(() => localTime(new Date()))
  const { busy, run, stale, error } = useStockCommand()
  const available = lot.received_qty - lot.returned_qty
  const conflict = Number(qty) > lot.available
  const [checked, confirm] = useState(false)
  const returnedAt = timestamp(at)
  const valid =
    !!returnedAt &&
    !!number.trim() &&
    !!reason.trim() &&
    /^[1-9]\d*$/.test(qty) &&
    Number(qty) <= available &&
    (!conflict || checked)
  function save() {
    if (!valid || !returnedAt) return
    const body = {
      receipt_line_id: lot.receipt_line_id,
      return_number: number.trim(),
      qty: Number(qty),
      reason: reason.trim(),
      returned_at: returnedAt,
    }
    void run(body, async (key) => {
      const saved = await api.registerReturn(balance.ledger_revision, body, key)
      onComplete('Возврат ' + saved.return_number + ' зарегистрирован по приёмке ' + lot.receipt_number)
    })
  }
  return (
    <Modal title="Возврат поставщику" locked={busy} onClose={onClose}>
      <div className="modal-body stack">
        <div>
          <h3>
            {line.sku} · {line.name}
          </h3>
          <p>
            Приёмка {lot.receipt_number} от {receiptTime(lot)}
          </p>
          <p className="note muted">
            На {when(balance.as_of)} в партии {available} {line.unit}, из них свободно {lot.available}{' '}
            {line.unit}
          </p>
        </div>
        <div className="stock-fields">
          <label className="control">
            Номер возврата
            <input
              data-focus
              required
              disabled={busy}
              value={number}
              maxLength={128}
              onChange={(e) => setNumber(e.target.value)}
            />
          </label>
          <label className="control">
            Количество, шт
            <input
              inputMode="numeric"
              required
              disabled={busy}
              value={qty}
              maxLength={10}
              onChange={(e) => {
                setQty(e.target.value)
                confirm(false)
              }}
            />
          </label>
        </div>
        {!!qty && (!/^[1-9]\d*$/.test(qty) || Number(qty) > available) && (
          <p className="alert warning" role="alert">
            Укажите целое число от 1 до {available}.
          </p>
        )}
        <label className="control">
          Когда вернули · {zone}
          <input
            type="datetime-local"
            step="1"
            required
            disabled={busy}
            value={at}
            onChange={(e) => setAt(e.target.value)}
          />
        </label>
        <label className="control">
          Причина
          <textarea
            disabled={busy}
            maxLength={1000}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
        </label>
        {conflict && Number(qty) <= available && (
          <label className="alert warning stock-confirm">
            <input
              type="checkbox"
              disabled={busy}
              checked={checked}
              onChange={(e) => confirm(e.target.checked)}
            />
            Возврат затронет согласованные счета. Подтверждаю фактический возврат и необходимость
            пересмотра.
          </label>
        )}
        <ErrorBox error={error} />
      </div>
      <footer className="modal-actions">
        <button className="button" disabled={busy} onClick={onClose}>
          {stale ? 'Обновить остатки' : 'Отмена'}
        </button>
        {!stale && (
          <button className="button primary" onClick={save} disabled={!valid || busy}>
            {busy ? 'Сохраняем…' : 'Зарегистрировать возврат'}
          </button>
        )}
      </footer>
    </Modal>
  )
}

export function ModeForm({ balance, onComplete, onClose }: StockProps) {
  const target = balance.mode === 'two_way' ? 'three_way' : 'two_way'
  const [basis, setBasis] = useState(balance.payment_basis)
  const [reason, setReason] = useState('')
  const [checked, check] = useState(false)
  const { busy, run, stale, error } = useStockCommand()
  const valid = !!reason.trim() && checked && (target === 'two_way' || basis === 'on_receipt')
  function save() {
    if (!valid) return
    const body: Types['ModeReview'] = {
      mode: target,
      payment_basis: basis,
      expected_ledger_revision: balance.ledger_revision,
      opening_balance_checked: checked,
      reason: reason.trim(),
    }
    void run(body, async (key) => {
      const saved = await api.changeMode(balance.order_id, balance.revision, body, key)
      onComplete('Режим изменён. Сохранена версия заказа ' + saved.version_no)
    })
  }
  return (
    <Modal
      title={target === 'three_way' ? 'Подключение склада' : 'Отключение склада'}
      locked={busy}
      onClose={onClose}
    >
      <div className="modal-body stack">
        <div>
          <h3>
            Заказ № {balance.order_number} · {balance.supplier_name}
          </h3>
          <p>Будет сохранена версия {balance.revision + 1}. Прежние сверки сохранят исходный режим.</p>
        </div>
        <p className="note">
          Сверьте ранее согласованные счета, поставки и возвраты. Если есть непогашенные обязательства
          или неучтённые распределения, оставьте режим без изменений.
        </p>
        <label className="control">
          Условие оплаты
          <select
            data-focus
            disabled={busy}
            value={basis}
            onChange={(e) => setBasis(e.target.value as typeof basis)}
          >
            <option value="unknown">Не указано</option>
            <option value="on_receipt">По факту приёмки</option>
            <option value="prepaid">Предоплата</option>
          </select>
        </label>
        {target === 'three_way' && basis !== 'on_receipt' && (
          <p className="note muted">Учёт партий доступен только при оплате по факту приёмки.</p>
        )}
        <label className="control">
          Основание
          <textarea
            value={reason}
            disabled={busy}
            maxLength={1000}
            onChange={(e) => setReason(e.target.value)}
          />
        </label>
        <label className="stock-confirm">
          <input
            type="checkbox"
            disabled={busy}
            checked={checked}
            onChange={(e) => check(e.target.checked)}
          />
          Я сверил начальные остатки и подтверждаю отсутствие неучтённых обязательств.
        </label>
        <ErrorBox error={error} />
      </div>
      <footer className="modal-actions">
        <button className="button" disabled={busy} onClick={onClose}>
          {stale ? 'Обновить остатки' : 'Отмена'}
        </button>
        {!stale && (
          <button className="button primary" disabled={!valid || busy} onClick={save}>
            {busy ? 'Сохраняем…' : 'Сохранить режим'}
          </button>
        )}
      </footer>
    </Modal>
  )
}

const zone = Intl.DateTimeFormat().resolvedOptions().timeZone
function localTime(date: Date) {
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 19)
}
function timestamp(value: string) {
  const date = new Date(value)
  if (!Number.isFinite(date.getTime()) || !localTime(date).startsWith(value)) return
  return date.toISOString()
}

export function CutoffForm({
  at,
  select,
  onClose,
}: {
  at: string
  select: (value: string) => void
  onClose: () => void
}) {
  const [date, setDate] = useState(() => localTime(new Date(at)))
  // Preserve the server's fractional seconds until the operator changes the time.
  const cutoff = date === localTime(new Date(at)) ? at : timestamp(date)
  return (
    <Modal title="Остатки на момент" onClose={onClose}>
      <div className="modal-body stack">
        <label className="control">
          Дата и время · {zone}
          <input
            data-focus
            type="datetime-local"
            step="1"
            required
            value={date}
            onChange={(e) => setDate(e.target.value)}
          />
        </label>
        <p className="muted note">
          Будут видны операции, проведённые по указанное время включительно. В этом режиме изменения
          недоступны.
        </p>
      </div>
      <footer className="modal-actions">
        <button className="button" onClick={onClose}>
          Отмена
        </button>
        <button className="button primary" disabled={!cutoff} onClick={() => cutoff && select(cutoff)}>
          Показать срез
        </button>
      </footer>
    </Modal>
  )
}
