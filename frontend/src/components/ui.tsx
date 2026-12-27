import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import {
  AlertCircle,
  ArrowUpFromLine,
  CheckCircle2,
  CircleAlert,
  CircleDashed,
  FileText,
  LoaderCircle,
  Search,
  SearchCheck,
  X,
} from 'lucide-react'
import { ApiError, message, type Types } from '../api/client'
import { checkLabels, states } from '../app/format'

export function Brand() {
  return (
    <span className="brand">
      <svg aria-hidden="true" viewBox="0 0 36 36" width="36" height="36">
        <rect x="1" y="1" width="34" height="34" rx="10" fill="#00796f" />
        <path
          d="M10 10Q10 8 12 8H20L26 14V19M10 10V26Q10 28 12 28H16M20 8V14H26M14 15H16M14 19H17"
          fill="none"
          stroke="#fff"
          strokeWidth="2"
          strokeLinejoin="round"
          strokeLinecap="round"
        />
        <path
          d="m19 24 3 3 6-7"
          fill="none"
          stroke="#94ffe0"
          strokeWidth="2.5"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
      DocLens
    </span>
  )
}

export function Modal({
  title,
  children,
  onClose,
  locked = false,
  wide = false,
}: {
  title: string
  children: ReactNode
  onClose: () => void
  locked?: boolean
  wide?: boolean
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const id = useId()
  useEffect(() => {
    const dialog = ref.current
    const previous = document.activeElement
    dialog?.showModal()
    const first = dialog?.querySelector<HTMLElement>('[data-focus]')
    first?.focus()
    return () => {
      dialog?.close()
      if (previous instanceof HTMLElement) previous.focus()
    }
  }, [])
  return (
    <dialog
      ref={ref}
      className={wide ? 'modal wide' : 'modal'}
      aria-labelledby={id}
      onCancel={(e) => {
        e.preventDefault()
        if (!locked) onClose()
      }}
    >
      <header className="modal-title">
        <h2 id={id}>{title}</h2>
        <button
          className="icon-btn"
          type="button"
          onClick={onClose}
          disabled={locked}
          aria-label="Закрыть"
        >
          <X />
        </button>
      </header>
      {children}
    </dialog>
  )
}

export function ErrorBox({ error, retry }: { error: unknown; retry?: () => void }) {
  if (!error) return null
  const cell =
    error instanceof ApiError && typeof error.details.cell === 'string' ? error.details.cell : null
  return (
    <div role="alert" className="alert error">
      <AlertCircle />
      <div>
        <strong>
          {cell && 'Ячейка ' + cell + '. '}
          {message(error)}
        </strong>
        {error instanceof ApiError && error.requestId && <small>Код обращения {error.requestId}</small>}
        {retry && (
          <button type="button" className="link" onClick={retry}>
            Повторить
          </button>
        )}
      </div>
    </div>
  )
}
export function Busy({ text = 'Загружаем данные…' }: { text?: string }) {
  return (
    <div role="status" className="busy">
      <LoaderCircle className="spin" />
      {text}
    </div>
  )
}

export function Dropzone({
  onFiles,
  accept,
  label,
  multiple = false,
  detail,
  disabled = false,
}: {
  onFiles: (files: File[]) => void
  accept: string
  label: string
  multiple?: boolean
  detail: string
  disabled?: boolean
}) {
  const [active, setActive] = useState(false)
  const id = useId()
  return (
    <label
      htmlFor={id}
      className={'drop' + (active ? ' active' : '')}
      onDragOver={(e) => {
        e.preventDefault()
        if (!disabled) setActive(true)
      }}
      onDragLeave={() => setActive(false)}
      onDrop={(e) => {
        e.preventDefault()
        setActive(false)
        if (!disabled && e.dataTransfer.files.length) onFiles([...e.dataTransfer.files])
      }}
    >
      <ArrowUpFromLine size={28} />
      <strong>{label}</strong>
      <span>или перетащите {multiple ? 'файлы' : 'файл'} сюда</span>
      <small>{detail}</small>
      <input
        data-focus
        id={id}
        disabled={disabled}
        type="file"
        aria-label={label}
        multiple={multiple}
        accept={accept}
        onChange={(e) => {
          if (e.target.files?.length) onFiles([...e.target.files])
          e.target.value = ''
        }}
      />
    </label>
  )
}

export function SearchBox({
  value,
  onChange,
  label,
}: {
  value: string
  onChange: (text: string) => void
  label: string
}) {
  return (
    <div className="searchbox">
      <Search />
      <input
        type="search"
        autoComplete="off"
        maxLength={128}
        placeholder={label}
        aria-label={label}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
      {value && (
        <button
          className="icon-btn"
          title="Очистить"
          aria-label="Очистить поиск"
          onClick={() => onChange('')}
        >
          <X />
        </button>
      )}
    </div>
  )
}
const icons = {
  matched: CheckCircle2,
  differences: CircleAlert,
  not_run: FileText,
  blocked: SearchCheck,
  ready: CheckCircle2,
  failed: AlertCircle,
  processing: LoaderCircle,
  queued: CircleDashed,
  cancelled: X,
}
export function Status({ status }: { status: Types['CheckStatus'] | Types['State'] }) {
  const Icon = icons[status]
  return (
    <span className={'badge ' + status}>
      <Icon className={status === 'processing' ? 'spin' : ''} />
      {{ ...checkLabels, ...states }[status]}
    </span>
  )
}
