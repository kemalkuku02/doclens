import { useState, useDeferredValue } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import {
  ChevronRight,
  FileText,
  SlidersHorizontal,
  UploadCloud,
  SearchX,
  RefreshCw,
} from 'lucide-react'
import { api, type Types } from '../../api/client'
import { day, money, mode, decisions } from '../../app/format'
import { useWorkspace } from '../../app/context'
import { Busy, ErrorBox, SearchBox, Status } from '../../components/ui'
import { Empty } from './Empty'
import { Upload } from './Upload'

export const processing = (status: Types['State']) => status === 'queued' || status === 'processing'
const statuses = [
  ['', 'Все счета'],
  ['blocked', 'На проверке'],
  ['differences', 'Расхождения'],
  ['matched', 'Совпало'],
  ['not_run', 'Без заказа'],
  ['failed', 'Ошибка'],
] as const

export function Inbox() {
  const [upload, setUpload] = useState(false)
  const [params, setParams] = useSearchParams()
  const [query, setQuery] = useState('')
  const deferred = useDeferredValue(query)
  const [filters, setFilters] = useState(false)
  const navigate = useNavigate()
  const cache = useQueryClient()
  const { notify } = useWorkspace()
  const status = params.get('status') ?? ''
  const options = {
    status,
    q: deferred,
    cursor: params.get('cursor'),
    since: params.get('since'),
    until: params.get('until'),
  }
  const list = useQuery({
    queryKey: ['inbox', options],
    queryFn: () => api.invoices(options),
    refetchInterval: (query) =>
      query.state.data?.items.some((item) => processing(item.processing_status)) ? 1500 : false,
  })
  const rows = list.data?.items ?? []
  function change(name: string, value: string) {
    setParams(
      (old) => {
        const fresh = new URLSearchParams(old)
        if (name !== 'cursor') fresh.delete('cursor')
        if (value) fresh.set(name, value)
        else fresh.delete(name)
        return fresh
      },
      { replace: name !== 'cursor' },
    )
  }
  function reset() {
    setQuery('')
    setParams({})
    setFilters(false)
  }
  const active = !!(deferred || params.size)
  const empty = !active && list.isSuccess && !rows.length
  return (
    <div className="page">
      <div className="page-heading">
        <h1>Входящие</h1>
        <button className="button primary" onClick={() => setUpload(true)}>
          <UploadCloud />
          Загрузить счета
        </button>
      </div>
      {empty ? (
        <section className="card">
          <Empty />
        </section>
      ) : (
        <section className="card">
          <div className="toolbar">
            <SearchBox
              value={query}
              onChange={(v) => {
                setQuery(v)
                if (params.has('cursor')) change('cursor', '')
              }}
              label="Поиск по номеру или поставщику"
            />
            <div className="row">
              <button
                className={'button ' + (filters || options.since || options.until ? 'active' : '')}
                aria-expanded={filters}
                onClick={() => setFilters(!filters)}
              >
                <SlidersHorizontal />
                Фильтры
              </button>
              <button
                className="button icon-btn"
                aria-label="Обновить список"
                title="Обновить список"
                onClick={() => void list.refetch()}
              >
                <RefreshCw className={list.isFetching ? 'spin' : ''} />
              </button>
            </div>
          </div>
          {filters && (
            <div className="extra-filters">
              <label className="control">
                С даты
                <input
                  type="date"
                  value={options.since ?? ''}
                  onChange={(e) => change('since', e.target.value)}
                />
              </label>
              <label className="control">
                По дату
                <input
                  type="date"
                  value={options.until ?? ''}
                  onChange={(e) => change('until', e.target.value)}
                />
              </label>
              <button className="link" onClick={reset}>
                Сбросить
              </button>
            </div>
          )}
          <div className="tabs" role="group" aria-label="Результат сверки">
            {statuses.map(([id, text]) => (
              <button key={id} aria-pressed={status === id} onClick={() => change('status', id)}>
                {text}
              </button>
            ))}
          </div>
          {list.isPending ? (
            <Busy />
          ) : list.isError ? (
            <ErrorBox error={list.error} retry={() => void list.refetch()} />
          ) : !rows.length ? (
            <div className="empty-small">
              <SearchX />
              <h2>Ничего не найдено</h2>
              <button className="link" onClick={reset}>
                Сбросить фильтры
              </button>
            </div>
          ) : (
            <>
              <div className="table-scroll inbox-scroll">
                <table className="inbox-table">
                  <thead>
                    <tr>
                      <th>Счёт</th>
                      <th>Поставщик</th>
                      <th className="right">Сумма</th>
                      <th>Сверка</th>
                      <th>Решение</th>
                      <th className="right">Вопросы</th>
                      <th aria-label="Открыть" />
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((item) => (
                      <tr
                        key={item.invoice_id}
                        className="clickable"
                        onClick={() => navigate('/invoices/' + item.invoice_id)}
                      >
                        <td>
                          <div className="doc-name">
                            <span className="file-icon">
                              <FileText />
                            </span>
                            <div>
                              <Link
                                to={'/invoices/' + item.invoice_id}
                                onClick={(e) => e.stopPropagation()}
                              >
                                {item.number ? '№ ' + item.number : item.filename}
                              </Link>
                              <small>{day(item.invoice_date ?? item.created_at)}</small>
                            </div>
                          </div>
                        </td>
                        <td className="supplier">{item.supplier_name || '—'}</td>
                        <td className="right strong">{money(item.total, false, item.currency)}</td>
                        <td>
                          {item.closed_as ? (
                            <span className="badge">
                              {item.closed_as === 'duplicate' ? 'Копия' : 'Заменён'}
                            </span>
                          ) : (
                            <Status status={item.check_status ?? item.processing_status} />
                          )}
                          <small>
                            {processing(item.processing_status)
                              ? `Страниц ${item.page_no} из ${item.page_count}`
                              : item.check_status === 'not_run'
                                ? 'Выберите заказ'
                                : mode(item.mode)}
                          </small>
                        </td>
                        <td>
                          {item.closed_as
                            ? 'Архив'
                            : item.decision_status
                              ? decisions[item.decision_status]
                              : '—'}
                        </td>
                        <td className="right">
                          {item.decision_status === 'accepted' ? 0 : (item.finding_count ?? '—')}
                        </td>
                        <td>
                          <ChevronRight />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {(options.cursor || list.data?.next_cursor) && (
                <div className="pager">
                  {options.cursor && (
                    <button className="button" onClick={() => change('cursor', '')}>
                      В начало
                    </button>
                  )}
                  {list.data?.next_cursor && (
                    <button
                      className="button"
                      onClick={() => change('cursor', list.data?.next_cursor ?? '')}
                    >
                      Далее
                      <ChevronRight />
                    </button>
                  )}
                </div>
              )}
            </>
          )}
        </section>
      )}
      {upload && (
        <Upload
          onClose={() => setUpload(false)}
          onBatch={(batch) => {
            reset()
            void cache.invalidateQueries({ queryKey: ['inbox'] })
            notify(
              `Принято файлов ${batch.items.filter((i) => i.invoice_id).length} из ${batch.items.length}`,
            )
          }}
        />
      )}
    </div>
  )
}
