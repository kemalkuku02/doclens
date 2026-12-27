import { useDeferredValue, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ClipboardList, ArrowRight } from 'lucide-react'
import { api, type InvoiceView, type Types } from '../../api/client'
import { day, money, mode } from '../../app/format'
import { useWorkspace } from '../../app/context'
import { Busy, ErrorBox, Modal, SearchBox } from '../../components/ui'
import type { Save } from './FieldEditor'

export function OrderPicker({
  data,
  close,
  save,
}: {
  data: InvoiceView
  close: () => void
  save: Save
}) {
  const { importOrder } = useWorkspace()
  const [input, setInput] = useState('')
  const q = useDeferredValue(input.trim())
  const [offset, setOffset] = useState(0)
  const [supplier, setSupplier] = useState(data.supplier_id ?? '')
  const [choice, choose] = useState<Types['OrderHeader'] | null>()
  const [error, setError] = useState<unknown>()
  const [busy, setBusy] = useState(false)
  const lock = useRef(false)
  const orders = useQuery({
    queryKey: ['orders', 'pick', q, offset],
    queryFn: () => api.listOrders(q, offset),
  })
  const suppliers = useQuery({ queryKey: ['suppliers'], queryFn: () => api.suppliers() })
  async function apply() {
    if (lock.current || choice === undefined) return
    lock.current = true
    setBusy(true)
    setError(undefined)
    try {
      const updated = await api.linkOrder(data, {
        order_version_id: choice?.version_id ?? null,
        supplier_id: supplier || undefined,
      })
      save(updated, choice ? 'Заказ выбран. Сверка пересчитана.' : 'Связь с заказом снята.')
      close()
    } catch (e) {
      setError(e)
    } finally {
      lock.current = false
      setBusy(false)
    }
  }
  return (
    <Modal title="Выбрать заказ" wide onClose={close} locked={busy}>
      <div className="modal-body stack">
        <label className="control">
          Поставщик в счёте
          <select
            value={supplier}
            disabled={busy || !suppliers.data}
            onChange={(e) => setSupplier(e.target.value)}
          >
            {!data.supplier_id && <option value="">Не определён</option>}
            {suppliers.data?.items.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name} · ИНН {s.inn} · {s.external_id}
              </option>
            ))}
          </select>
        </label>
        <ErrorBox error={suppliers.error} retry={() => void suppliers.refetch()} />
        <div className="row picker-search">
          <SearchBox
            value={input}
            label="Номер заказа или поставщик"
            onChange={(v) => {
              setInput(v)
              setOffset(0)
              choose(undefined)
            }}
          />
          <button
            className="link"
            disabled={busy}
            onClick={() => {
              close()
              importOrder()
            }}
          >
            <ClipboardList />
            Загрузить заказ
          </button>
        </div>
        {orders.isPending ? (
          <Busy />
        ) : orders.error ? (
          <ErrorBox error={orders.error} retry={() => void orders.refetch()} />
        ) : (
          <div role="radiogroup" aria-label="Доступные заказы" className="choice-list">
            {orders.data?.items.map((o) => (
              <label key={o.version_id} className="order-choice">
                <input
                  type="radio"
                  name="order"
                  value={o.version_id}
                  checked={choice?.version_id === o.version_id}
                  onChange={() => choose(o)}
                  disabled={busy}
                />
                <span>
                  <strong>№ {o.number}</strong> от {day(o.date)} · версия {o.version_no}
                  <small>
                    {o.supplier_name} · ИНН {o.supplier_inn}
                  </small>
                </span>
                <span className="right">
                  <strong>{money(o.total, false, o.currency)}</strong>
                  <small>{mode(o.mode)}</small>
                </span>
              </label>
            ))}
            {!orders.data?.items.length && <p className="nothing">Подходящих заказов нет</p>}
            {data.order && (
              <label className="order-choice">
                <input
                  type="radio"
                  name="order"
                  disabled={busy}
                  checked={choice === null}
                  onChange={() => choose(null)}
                />
                Снять связь с заказом
              </label>
            )}
          </div>
        )}
        {(offset > 0 || orders.data?.next != null) && (
          <div className="row">
            <button
              className="button"
              disabled={!offset}
              onClick={() => {
                setOffset(offset - 100)
                choose(undefined)
              }}
            >
              Назад
            </button>
            <button
              className="button"
              disabled={orders.data?.next == null}
              onClick={() => {
                setOffset(orders.data?.next ?? 0)
                choose(undefined)
              }}
            >
              Дальше
            </button>
          </div>
        )}
        <ErrorBox error={error} />
      </div>
      <footer className="modal-actions">
        <button className="button plain" disabled={busy} onClick={close}>
          Отмена
        </button>
        <button className="button primary" disabled={busy || choice === undefined} onClick={apply}>
          {choice === null ? 'Снять связь' : 'Сверить с заказом'}
          <ArrowRight />
        </button>
      </footer>
    </Modal>
  )
}
