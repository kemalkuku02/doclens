import { useDeferredValue, useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { ChevronRight, Warehouse, ClipboardList, Download, FileSpreadsheet } from 'lucide-react'
import { api } from '../../api/client'
import { useWorkspace } from '../../app/context'
import { money, day, mode } from '../../app/format'
import { Busy, ErrorBox, Modal, SearchBox } from '../../components/ui'

function OrderDetail({ id, close }: { id: string; close: () => void }) {
  const [version, setVersion] = useState<number>()
  const current = useQuery({
    queryKey: ['orders', 'detail', id, version],
    queryFn: () => api.getOrder(id, version),
  })
  const order = current.data
  return (
    <Modal title={order ? 'Заказ № ' + order.number : 'Позиции заказа'} wide onClose={close}>
      <div className="modal-body stack">
        {current.isPending ? (
          <Busy />
        ) : order ? (
          <>
            <div className="split">
              <div>
                <h3>{order.supplier_name}</h3>
                <p className="muted">
                  ИНН {order.supplier_inn} · {day(order.date)}
                </p>
              </div>
              <label className="control">
                Версия
                <select
                  value={order.version_no}
                  onChange={(event) => setVersion(Number(event.target.value))}
                >
                  {Array.from(
                    { length: Number(order.current_revision ?? order.version_no) },
                    (_, i) => i + 1,
                  ).map((n) => (
                    <option key={n}>{n}</option>
                  ))}
                </select>
              </label>
            </div>
            <div role="region" aria-label="Состав заказа" className="table-scroll" tabIndex={0}>
              <table>
                <thead>
                  <tr>
                    <th>Артикул</th>
                    <th>Наименование</th>
                    <th className="right">Кол-во</th>
                    <th className="right">Цена</th>
                    <th className="right">Сумма</th>
                  </tr>
                </thead>
                <tbody>
                  {order.lines.map((line) => (
                    <tr key={line.line_id}>
                      <td>{line.sku}</td>
                      <td>{line.name}</td>
                      <td className="right">
                        {line.qty} {line.unit}
                      </td>
                      <td className="right">{money(line.price)}</td>
                      <td className="right">{money(line.line_total)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="split">
              <span>{order.vat_included ? 'Включая НДС ' + money(order.vat_total) : 'Без НДС'}</span>
              <strong className="sum">{money(order.total)}</strong>
            </div>
          </>
        ) : (
          <ErrorBox error={current.error} retry={() => void current.refetch()} />
        )}
      </div>
      <footer className="modal-actions">
        <Link className="button" to={'/orders/' + id + '/receipts'}>
          <Warehouse />
          Приёмки и остатки
        </Link>
        <button className="button" onClick={close}>
          Готово
        </button>
      </footer>
    </Modal>
  )
}

export function Orders() {
  const { importOrder } = useWorkspace()
  const [query, setQuery] = useState('')
  const [offset, setOffset] = useState(0)
  const [selected, setSelected] = useState<string>()
  const search = useDeferredValue(query)
  const orders = useQuery({
    queryKey: ['orders', 'list', search, offset],
    queryFn: () => api.listOrders(search, offset),
  })
  return (
    <div className="page">
      <div className="page-heading">
        <h1>Заказы</h1>
        <button className="button primary" onClick={importOrder}>
          <FileSpreadsheet />
          Импортировать заказ
        </button>
      </div>
      <section className="card">
        <div className="toolbar">
          <SearchBox
            label="Поиск по номеру или поставщику"
            value={query}
            onChange={(v) => {
              setQuery(v)
              setOffset(0)
            }}
          />
          <a className="button" download href="/api/v1/imports/orders/template">
            <Download />
            Скачать шаблон
          </a>
        </div>
        {orders.isPending ? (
          <Busy />
        ) : orders.isError ? (
          <ErrorBox error={orders.error} retry={() => void orders.refetch()} />
        ) : orders.data.items.length === 0 ? (
          <div className="empty-small">
            <ClipboardList />
            <h2>{search ? 'Заказы не найдены' : 'Добавьте первый заказ'}</h2>
            <p>
              {search
                ? 'Проверьте номер или название поставщика.'
                : 'Заполните шаблон Excel и загрузите его для сравнения со счётом.'}
            </p>
          </div>
        ) : (
          <div className="table-scroll" tabIndex={0} role="region" aria-label="Список заказов">
            <table>
              <thead>
                <tr>
                  <th>Заказ</th>
                  <th>Поставщик</th>
                  <th>Режим</th>
                  <th className="right">Позиций</th>
                  <th className="right">Сумма</th>
                  <th>Версия</th>
                  <th>Склад</th>
                  <th aria-label="Просмотр" />
                </tr>
              </thead>
              <tbody>
                {orders.data.items.map((o) => (
                  <tr key={o.order_id} className="clickable" onClick={() => setSelected(o.order_id)}>
                    <td>
                      <button className="link" onClick={() => setSelected(o.order_id)}>
                        № {o.number}
                      </button>
                      <small>{day(o.date)}</small>
                    </td>
                    <td>
                      {o.supplier_name}
                      <small>ИНН {o.supplier_inn}</small>
                    </td>
                    <td>{mode(o.mode)}</td>
                    <td className="right">{o.row_count}</td>
                    <td className="right strong">{money(o.total)}</td>
                    <td>{o.version_no}</td>
                    <td>
                      <Link
                        onClick={(e) => e.stopPropagation()}
                        className="link"
                        to={'/orders/' + o.order_id + '/receipts'}
                        aria-label={'Остатки заказа № ' + o.number}
                      >
                        <Warehouse />
                        Остатки
                      </Link>
                    </td>
                    <td>
                      <ChevronRight />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {(offset > 0 || orders.data?.next) && (
          <div className="pager">
            <button
              className="button"
              disabled={!offset}
              onClick={() => setOffset(Math.max(offset - 100, 0))}
            >
              Назад
            </button>
            <button
              className="button"
              disabled={!orders.data?.next}
              onClick={() => setOffset(orders.data?.next ?? 0)}
            >
              Далее
            </button>
          </div>
        )}
      </section>
      {selected && <OrderDetail id={selected} close={() => setSelected(undefined)} />}
    </div>
  )
}
