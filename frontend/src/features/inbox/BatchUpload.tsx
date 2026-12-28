import { useState, useRef } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, CheckCircle2, FileWarning, FileUp, LoaderCircle, RotateCw, X } from 'lucide-react'
import { api, ApiError, type Types } from '../../api/client'
import { ErrorBox } from '../../components/ui'
import { states } from '../../app/format'
import './BatchUpload.css'

const active = (value: Types['State']) => value === 'queued' || value === 'processing'
const reasons: Record<string, string> = {
  MODEL_UNAVAILABLE:
    'Не установлены проверенные веса OCR. Выполните python scripts/prepare_models.py и повторите обработку.',
  PARSE_TIMEOUT:
    'Превышено время разбора. Проверьте качество страниц и подготовьте менее объёмную копию файла.',
  LIMIT_EXCEEDED: 'Превышены лимиты. Проверьте размер и разрешение страниц.',
  LEASE_EXHAUSTED: 'Обработка прервалась несколько раз. Проверьте доступность обработчика.',
  SOURCE_CHANGED: 'Не удалось проверить исходный файл. Загрузите исправную копию.',
  INVALID_FILE: 'Проверьте исходный PDF, PNG или JPEG.',
  STALE_RESULT: 'Счёт изменился во время обработки. Откройте актуальную версию.',
  TEMPORARY: 'Обработчик временно недоступен. Повторите попытку.',
}
function Failure({ code, id }: { code: string | null; id: string }) {
  return (
    <div role="alert">
      <p>
        {reasons[code ?? ''] ?? 'Не удалось обработать файл. Проверьте оригинал и повторите попытку.'}
      </p>
      <small>Код обращения {id}</small>
    </div>
  )
}
export function JobProgress({
  initialError,
  id,
  ready = false,
  compact = false,
}: {
  id: string
  initialError?: string | null
  ready?: boolean
  compact?: boolean
}) {
  const [current, follow] = useState(id)
  const cache = useQueryClient()
  const query = useQuery({
    queryKey: ['job', current],
    queryFn: ({ signal }) => api.job(current, signal),
    enabled: !ready,
    retry: 1,
    refetchOnWindowFocus: false,
    refetchInterval: ({ state }) =>
      state.status !== 'error' && state.data && active(state.data.status) ? 1200 : false,
  })
  const job = query.data
  const change = useMutation({
    mutationFn: (action: 'retry' | 'cancel') => api.jobAction(job!, action),
    onSuccess: async (next) => {
      await cache.cancelQueries({ queryKey: ['job', current] })
      if (next.id !== current) {
        cache.setQueryData(['job', current], { ...job, allowed_actions: [] })
        follow(next.id)
      }
      cache.setQueryData(['job', next.id], next)
      void cache.invalidateQueries({ queryKey: ['inbox'] })
      void cache.invalidateQueries({ queryKey: ['invoice', next.invoice_id] })
      void cache.invalidateQueries({ queryKey: ['history', next.invoice_id] })
    },
    onError: () => void query.refetch(),
  })
  if (ready || job?.status === 'ready')
    return (
      <span className="job-done">
        <CheckCircle2 />
        <span>Готово</span>
      </span>
    )
  if (query.isError)
    return (
      <>
        {initialError && current === id && <Failure code={initialError} id={id} />}
        <ErrorBox error={query.error} retry={() => void query.refetch()} />
      </>
    )
  if (!job && initialError && current === id) return <Failure code={initialError} id={id} />
  if (!job) return <span role="status">Уточняем статус…</span>
  const running = active(job.status)
  return (
    <div className="job-progress" onClick={(e) => e.stopPropagation()}>
      {!compact && (
        <>
          <div className="job-description" aria-live="polite">
            {running ? <LoaderCircle className="spin" /> : null}
            {running && job.cancel_requested
              ? 'Останавливаем после текущей страницы…'
              : states[job.status]}
            {running && (
              <span>
                Страниц {job.page_no} из {job.page_count}
              </span>
            )}
          </div>
          {running && (
            <progress value={job.page_no} max={job.page_count || 1} aria-label="Обработано страниц" />
          )}
          {job.status === 'failed' && <Failure code={job.error_code} id={job.id} />}
          {job.status === 'queued' && job.attempt > 0 && (
            <small>Ожидаем автоматического повтора · попытка {job.attempt + 1} из 3</small>
          )}
        </>
      )}
      {job.allowed_actions.includes('retry') && (
        <button className="link" disabled={change.isPending} onClick={() => change.mutate('retry')}>
          <RotateCw />
          Повторить обработку
        </button>
      )}
      {job.allowed_actions.includes('cancel') && (
        <button className="link" disabled={change.isPending} onClick={() => change.mutate('cancel')}>
          <X />
          Отменить обработку
        </button>
      )}
      <ErrorBox error={change.error} />
    </div>
  )
}

type Result = Types['UploadItem']
function BatchItem({
  source,
  original,
  onChange,
}: {
  source: Result
  original: File
  onChange: (batch: Types['Batch']) => void
}) {
  const [item, show] = useState(source)
  const file = useRef(original)
  const attempt = useRef('')
  const replace = useMutation({
    mutationFn: () => api.createInvoices([file.current], attempt.current, [source.item_id]),
    onSuccess: (batch) => {
      show(batch.items[0]!)
      onChange(batch)
    },
  })
  function resend(next: File, replay = false) {
    if (replace.isPending) return
    if (!replay) attempt.current = crypto.randomUUID()
    file.current = next
    replace.mutate()
  }
  return (
    <div className="file-result">
      <div className="file-info">
        <strong>{item.filename}</strong>
        {item.existing && <small>Уже загружен</small>}
        {item.job_id && (
          <JobProgress key={item.job_id} id={item.job_id} ready={item.status === 'ready'} />
        )}
        {item.error && (
          <>
            <div className="file-problem">
              <FileWarning />
              <span>{item.error.message}. Выберите PDF, PNG или JPEG.</span>
            </div>
            <small>Код обращения {item.request_id}</small>
            <div className="row">
              <button
                className="link"
                onClick={() =>
                  resend(file.current, !!replace.error && !(replace.error instanceof ApiError))
                }
                disabled={replace.isPending}
              >
                <RotateCw />
                {replace.isPending ? 'Проверяем…' : 'Повторить'}
              </button>
              <label className="link replace-file">
                <FileUp />
                Заменить
                <input
                  type="file"
                  accept=".pdf,.png,.jpg,.jpeg"
                  aria-label={'Заменить ' + item.filename}
                  disabled={replace.isPending}
                  onChange={(event) => {
                    const selected = event.currentTarget.files?.[0]
                    event.currentTarget.value = ''
                    if (selected) resend(selected)
                  }}
                />
              </label>
            </div>
            <ErrorBox error={replace.error} />
          </>
        )}
      </div>
      {item.invoice_id && (
        <Link className="link" to={'/invoices/' + item.invoice_id}>
          Открыть
          <ArrowRight />
        </Link>
      )}
    </div>
  )
}

export function BatchUpload({
  batch,
  files,
  onChange,
}: {
  batch: Types['Batch']
  files: File[]
  onChange: (batch: Types['Batch']) => void
}) {
  return (
    <div className="batch-results">
      {batch.items.map((item, i) => (
        <BatchItem key={item.item_id} source={item} original={files[i]!} onChange={onChange} />
      ))}
    </div>
  )
}
