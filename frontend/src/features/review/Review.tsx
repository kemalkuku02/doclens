import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type PointerEvent,
} from 'react'
import { Link, useParams } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowLeft,
  ChevronDown,
  ClipboardList,
  Download,
  History,
  RefreshCw,
  ShieldAlert,
} from 'lucide-react'
import { api, type Field, type InvoiceView } from '../../api/client'
import { decisions, day, money, when } from '../../app/format'
import { useWorkspace } from '../../app/context'
import { Busy, ErrorBox, Status } from '../../components/ui'
import { PageCanvas } from '../../components/PageCanvas'
import { processing } from '../inbox/Inbox'
import { DecisionControls } from '../checks/DecisionDialog'
import { ExportPanel } from '../checks/ExportPanel'
import { Findings } from '../checks/Findings'
import { OrderPicker } from './OrderPicker'
import { Positions } from './Positions'
import './Review.css'

export function Review({ snapshot = false }: { snapshot?: boolean }) {
  const { id = '' } = useParams()
  const item = useQuery({
    queryKey: [snapshot ? 'check' : 'invoice', id],
    queryFn: () => (snapshot ? api.getCheck(id) : api.getInvoice(id)),
    refetchOnWindowFocus: false,
    refetchInterval: (q) => (q.state.data && processing(q.state.data.processing_status) ? 1200 : false),
  })
  const data = item.data
  if (data?.check)
    return <Document key={id} data={data} snapshot={snapshot} reload={() => void item.refetch()} />
  return (
    <div className="page stack">
      <Link to="/inbox" className="link">
        <ArrowLeft />
        Входящие
      </Link>
      {item.isPending ? (
        <Busy />
      ) : item.error ? (
        <ErrorBox error={item.error} retry={() => void item.refetch()} />
      ) : (
        data && (
          <div className="panel stack">
            <h1>{data.filename}</h1>
            <Status status={data.processing_status} />
            {processing(data.processing_status) ? (
              <Busy text="Обрабатываем счёт…" />
            ) : (
              <p role="alert">
                {data.error_code === 'MODEL_UNAVAILABLE' ? (
                  <>
                    Для распознавания нужны проверенные веса OCR. На компьютере с DocLens выполните{' '}
                    <code>python scripts/prepare_models.py</code> и повторите обработку. Текстовые PDF
                    доступны и без весов.
                  </>
                ) : data.error_code === 'PARSE_TIMEOUT' ? (
                  'Превышено время разбора. Проверьте качество страниц и подготовьте менее объёмную копию файла.'
                ) : data.error_code === 'LIMIT_EXCEEDED' ? (
                  'Документ превышает лимиты обработки. Уменьшите разрешение скана, сохранив читаемость цифр.'
                ) : (
                  <>
                    Проверьте исходный PDF, PNG или JPEG и загрузите исправленный файл.{' '}
                    {data.error_code}
                  </>
                )}
              </p>
            )}
            <a
              className="link"
              download
              href={`/api/v1/invoices/${id}/versions/${data.document_version_id}/original`}
            >
              <Download />
              Скачать оригинал
            </a>
          </div>
        )
      )}
    </div>
  )
}

function Sizer({
  vertical,
  value,
  change,
}: {
  vertical?: boolean
  value: number
  change: (n: number) => void
}) {
  const min = vertical ? 35 : 18
  const max = vertical ? 63 : 48
  const limit = (v: number) => change(Math.max(min, Math.min(max, Math.round(v))))
  function move(e: PointerEvent<HTMLDivElement>) {
    if (!e.currentTarget.hasPointerCapture(e.pointerId)) return
    const parent = e.currentTarget.parentElement!.getBoundingClientRect()
    limit(
      (vertical
        ? (e.clientX - parent.left) / parent.width
        : (parent.bottom - e.clientY) / parent.height) * 100,
    )
  }
  return (
    <div
      className={'sizer ' + (vertical ? 'vertical' : 'horizontal')}
      role="separator"
      aria-label={vertical ? 'Ширина оригинала' : 'Высота таблицы'}
      tabIndex={0}
      aria-orientation={vertical ? 'vertical' : 'horizontal'}
      aria-valuemin={min}
      aria-valuemax={max}
      aria-valuenow={value}
      onPointerDown={(e) => e.currentTarget.setPointerCapture(e.pointerId)}
      onPointerMove={move}
      onDoubleClick={() => change(vertical ? 55 : 25)}
      onKeyDown={(e) => {
        if (e.key === 'Home') limit(min)
        else if (e.key === 'End') limit(max)
        else if (e.key === (vertical ? 'ArrowRight' : 'ArrowUp')) limit(value + 3)
        else if (e.key === (vertical ? 'ArrowLeft' : 'ArrowDown')) limit(value - 3)
        else return
        e.preventDefault()
      }}
    />
  )
}

interface Selection {
  field?: string
  question?: string
  focus?: boolean
  page?: number
}
function Document({
  data,
  snapshot,
  reload,
}: {
  data: InvoiceView
  snapshot: boolean
  reload: () => void
}) {
  const cache = useQueryClient()
  const { notify } = useWorkspace()
  const check = data.check!
  const { invoice, order, invoice_id: id } = data
  const findings = check.findings
  const [selection, select] = useState<Selection>()
  const [focusKey, focus] = useState(0)
  const [tab, switchTo] = useState('check')
  const [width, resize] = useState(55)
  const [height, setHeight] = useState(25)
  const [picker, setPicker] = useState<InvoiceView>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>()
  const review = useRef<HTMLDivElement>(null)
  const stale = check.freshness === 'stale'
  const readOnly = snapshot || stale || !!data.closed_as || check.decision_status === 'accepted'
  const issue = selection
    ? findings.find((f) =>
        selection.question ? f.id === selection.question : f.field_id && f.field_id === selection.field,
      )
    : findings[0]
  const selected =
    data.fields.find((f) => f.id === (selection?.field ?? issue?.field_id)) ??
    (!issue && !selection ? data.fields.find((f) => f.field_type === 'price') : undefined)
  const index = issue ? findings.indexOf(issue) : -1
  const moneyDelta = check.amounts?.total_delta
  function choose(i: number) {
    if (i === -1) {
      select(undefined)
      return
    }
    const next = findings[i]
    if (!next) return
    select({ field: next.field_id ?? undefined, question: next.id })
    focus((k) => k + 1)
  }
  useEffect(() => {
    function navigate(e: KeyboardEvent) {
      if (
        !e.altKey ||
        e.ctrlKey ||
        e.metaKey ||
        document.querySelector('dialog[open]') ||
        (e.target instanceof Element && e.target.closest('input,textarea,select,[contenteditable]'))
      )
        return
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault()
        choose(e.key === 'ArrowDown' ? index + 1 : index - 1)
      }
    }
    window.addEventListener('keydown', navigate)
    return () => window.removeEventListener('keydown', navigate)
  })
  useLayoutEffect(() => {
    const panel = review.current?.querySelector('.finding-content')
    if (panel) panel.scrollTop = 0
    if (selection?.focus) document.getElementById('field-heading')?.focus()
  }, [selection])
  function pick(f: Field, fromCanvas = false, page?: number) {
    select({ field: f.id, focus: fromCanvas, page })
    switchTo('check')
    focus((k) => k + 1)
    if (!fromCanvas && window.innerWidth <= 1024) review.current?.scrollIntoView?.({ block: 'start' })
  }
  function save(updated: InvoiceView, notice: string) {
    cache.setQueryData(['invoice', id], updated)
    if (updated.previous_invoice_id)
      void cache.invalidateQueries({ queryKey: ['invoice', updated.previous_invoice_id] })
    for (const name of ['inbox', 'history', 'check']) void cache.invalidateQueries({ queryKey: [name] })
    setError(undefined)
    notify(notice)
  }
  async function recheck() {
    if (busy) return
    setBusy(true)
    setError(undefined)
    try {
      save(await api.recheck(data), 'Сверка обновлена.')
      select(undefined)
    } catch (e) {
      setError(e)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="review-page">
      <header className="review-title">
        <div className="review-id">
          <Link
            className="icon-btn back"
            to={snapshot ? '/invoices/' + id : '/inbox'}
            aria-label={snapshot ? 'К текущей версии' : 'Входящие'}
          >
            <ArrowLeft />
          </Link>
          <h1>{invoice?.number ? 'Счёт № ' + invoice.number : data.filename}</h1>
          <span className="document-date">от {day(invoice?.date)}</span>
          <span className="vendor">{invoice?.supplier_name}</span>
        </div>
        <div className="review-version">
          {data.previous_invoice_id && (
            <Link className="link" to={'/invoices/' + data.previous_invoice_id}>
              Редакция {data.edition} · предыдущая
            </Link>
          )}
          <span>Версия {data.revision}</span>
          <Link className="link" to={'/invoices/' + id + '/history'}>
            <History />
            История
          </Link>
        </div>
        <div className="order-strip">
          <button
            className="button"
            disabled={snapshot || !data.allowed_actions.includes('link_order')}
            onClick={() => setPicker(data)}
          >
            <ClipboardList />
            {order ? 'Заказ № ' + order.number + ' · в. ' + order.version_no : 'Выбрать заказ'}
            <ChevronDown />
          </button>
          {data.closed_as ? (
            <Link className="link" to={'/invoices/' + data.canonical_id}>
              {data.closed_as === 'duplicate'
                ? 'Копия · открыть исходный счёт'
                : 'Заменён · открыть новую редакцию'}
            </Link>
          ) : (
            <Status status={check.check_status} />
          )}
          {order && (
            <span className="mode-text">
              {check.mode === 'two_way'
                ? 'Сверка с заказом · Склад не проверялся'
                : 'Сверка с приёмкой'}
            </span>
          )}
          {snapshot && (
            <span className="mode-text">
              Снимок от {when(check.as_of)} · правила {check.policy_version} · только чтение
            </span>
          )}
          {stale && (
            <span className="outdated">
              <ShieldAlert />
              Сверка устарела. Выберите актуальную версию заказа.
            </span>
          )}
        </div>
        <span className="review-total">
          По счёту <strong>{money(invoice?.total, false, invoice?.currency)}</strong>
        </span>
      </header>
      <div
        className="work-area"
        style={{ '--split': width + '%', '--rows': height + '%' } as CSSProperties}
      >
        <div className="review-columns" ref={review} data-tab={tab}>
          <div className="tabs review-tabs">
            <button
              aria-pressed={tab === 'original'}
              onClick={() => {
                switchTo('original')
                focus((k) => k + 1)
              }}
            >
              Оригинал
            </button>
            <button aria-pressed={tab === 'check'} onClick={() => switchTo('check')}>
              Проверка
            </button>
          </div>
          <PageCanvas
            data={data}
            selected={selected}
            focusKey={focusKey}
            focusPage={selection?.page}
            onSelect={(f, page) => pick(f, true, page)}
          />
          <Sizer vertical value={width} change={resize} />
          <Findings
            data={data}
            selected={selected}
            issue={issue}
            index={index}
            choose={choose}
            source={(page) => {
              select({ field: selected?.id, question: issue?.id, page })
              switchTo('original')
              focus((k) => k + 1)
            }}
            save={save}
            readOnly={readOnly}
            openOrder={() => setPicker(data)}
          />
        </div>
        <Sizer value={height} change={setHeight} />
        <Positions data={data} selected={selected} onSelect={pick} />
      </div>
      <footer className="review-footer">
        <div className="review-sum">
          {check.is_partial
            ? 'Частично проверено'
            : moneyDelta != null
              ? 'Общая разница'
              : 'Сверка не завершена'}
          {moneyDelta != null && !check.is_partial && (
            <strong className={moneyDelta !== '0.00' ? 'delta' : ''}>
              {money(moneyDelta, true, invoice?.currency)}
            </strong>
          )}
          {check.positive &&
            check.negative &&
            check.positive !== '0.00' &&
            check.negative !== '0.00' && (
              <small>
                Рост {money(check.positive, true)} · Снижение {money(check.negative, true)}
              </small>
            )}
        </div>
        <span className="decision-label">{decisions[check.decision_status]}</span>
        <div className="row review-actions">
          <ExportPanel data={data} />
          {!snapshot && data.allowed_actions.includes('recheck') && (
            <button className="button" disabled={busy} onClick={recheck}>
              <RefreshCw />
              {busy ? 'Проверяем…' : 'Проверить заново'}
            </button>
          )}
          <DecisionControls data={data} busy={busy} save={save} snapshot={snapshot} />
        </div>
        {error != null && (
          <div className="footer-error">
            <ErrorBox error={error} />
            <button
              className="link"
              onClick={() => {
                reload()
                setError(undefined)
              }}
            >
              Обновить счёт
            </button>
          </div>
        )}
      </footer>
      {picker && (
        <OrderPicker
          data={picker}
          close={() => setPicker(undefined)}
          save={(updated, msg) => {
            select(undefined)
            switchTo('check')
            save(updated, msg)
            focus((k) => k + 1)
          }}
        />
      )}
    </div>
  )
}
