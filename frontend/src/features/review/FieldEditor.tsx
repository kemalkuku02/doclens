import { useRef, useState } from 'react'
import { Check, CheckCheck, ChevronDown, Focus, PencilLine, ScanLine } from 'lucide-react'
import { api, ApiError, type Field, type InvoiceView } from '../../api/client'
import { when } from '../../app/format'
import { ErrorBox, Modal } from '../../components/ui'
import { PageCanvas, type ManualRegion } from '../../components/PageCanvas'
import { display, fieldLabel, inputValue, isMoney, isUncertain, parseInput } from './fields'

export type Save = (view: InvoiceView, notice: string) => void

function CorrectionDialog({
  base,
  field,
  close,
  save,
}: {
  base: InvoiceView
  field: Field
  close: () => void
  save: Save
}) {
  const [current, setCurrent] = useState(base)
  const [value, setValue] = useState(inputValue(field))
  const [reason, setReason] = useState('')
  const [region, setRegion] = useState<ManualRegion>()
  const [drawing, setDrawing] = useState(false)
  const areaButton = useRef<HTMLButtonElement>(null)
  const [changed, setChanged] = useState(false)
  const [error, setError] = useState<unknown>()
  const [invalid, setInvalid] = useState('')
  const [busy, setBusy] = useState(false)
  const [discard, setDiscard] = useState(false)
  const lock = useRef(false)
  const [stale, setStale] = useState(false)
  const actual = current.fields.find((f) => f.id === field.id)
  const key = field.field_type
  function cancel() {
    if (reason || value !== inputValue(field) || region) setDiscard(true)
    else close()
  }
  async function refresh() {
    setBusy(true)
    try {
      const latest = await api.getInvoice(current.invoice_id)
      setCurrent(latest)
      setStale(false)
      setChanged(true)
      setError(undefined)
    } catch (e) {
      setError(e)
    } finally {
      setBusy(false)
    }
  }
  async function submit() {
    if (lock.current || busy || stale || !actual || !current.allowed_actions.includes('correct_field'))
      return
    let next
    setInvalid('')
    try {
      next = parseInput(key, value)
    } catch (e) {
      setInvalid((e as Error).message)
      return
    }
    if (!reason.trim()) {
      setInvalid('Укажите основание исправления.')
      return
    }
    if (next === actual.effective_value) {
      setInvalid('Значение не изменилось. Если цифра верна, подтвердите её.')
      return
    }
    lock.current = true
    setBusy(true)
    setError(undefined)
    try {
      const updated = await api.correct(current, actual.id, {
        value: next,
        reason: reason.trim(),
        evidence: region,
      })
      const removed =
        current.check?.findings.filter((old) => !updated.check?.findings.some((f) => f.id === old.id))
          .length ?? 0
      save(
        updated,
        removed
          ? 'Исправление сохранено. Снято вопросов — ' + removed
          : 'Исправление сохранено. Сверка пересчитана.',
      )
      close()
    } catch (e) {
      if (e instanceof ApiError && e.code === 'VERSION_CONFLICT') setStale(true)
      else setError(e)
    } finally {
      lock.current = false
      setBusy(false)
    }
  }
  if (discard)
    return (
      <Modal title="Отменить исправление?" onClose={() => setDiscard(false)}>
        <div className="modal-body">Введённые данные не сохранятся.</div>
        <footer className="modal-actions">
          <button className="button plain" onClick={close}>
            Удалить черновик
          </button>
          <button className="button primary" onClick={() => setDiscard(false)}>
            Продолжить правку
          </button>
        </footer>
      </Modal>
    )
  return (
    <Modal locked={busy} onClose={cancel} title="Исправить прочитанное значение" wide={drawing}>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          void submit()
        }}
      >
        <div className="modal-body stack">
          <div className="source-value">
            <span>{fieldLabel(field)} · в исходном тексте</span>
            <strong>{field.raw_text ?? 'Фрагмент не найден'}</strong>
          </div>
          {stale ? (
            <div className="alert warning" role="alert">
              <div>
                <strong>Есть новая версия</strong>
                <p>Оператор изменил счёт. Черновик сохранён в этом окне.</p>
                <button type="button" className="link" onClick={refresh} disabled={busy}>
                  Перечитать и сравнить
                </button>
              </div>
            </div>
          ) : null}
          <ErrorBox error={error} />
          {changed && (
            <div className="alert warning">
              Версия {current.revision}.{' '}
              {actual
                ? 'Сейчас в счёте ' +
                  display(key, actual.effective_value) +
                  '. Сравните с вашей правкой и подтвердите сохранение.'
                : 'Исходного поля больше нет. Закройте окно и откройте счёт повторно.'}
            </div>
          )}
          <label className="control">
            Новое значение
            {key === 'vat_included' ? (
              <select data-focus required value={value} onChange={(e) => setValue(e.target.value)}>
                <option value="">Выберите</option>
                <option value="true">Включён</option>
                <option value="false">Без НДС</option>
              </select>
            ) : (
              <input
                data-focus
                autoComplete="off"
                type={key === 'date' ? 'date' : 'text'}
                inputMode={
                  isMoney(key) || key === 'vat_rate' ? 'decimal' : key === 'qty' ? 'numeric' : 'text'
                }
                required
                value={value}
                maxLength={1024}
                onChange={(e) => setValue(e.target.value)}
              />
            )}
          </label>
          <label className="control">
            Основание
            <textarea
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              maxLength={1000}
              rows={2}
              placeholder="Что указано в оригинале?"
              required
            />
          </label>
          <div>
            <button
              ref={areaButton}
              type="button"
              className="link"
              aria-expanded={drawing}
              onClick={() => setDrawing(!drawing)}
            >
              <ScanLine />
              {drawing
                ? 'Закрыть просмотр'
                : region
                  ? 'Изменить область'
                  : 'Указать область на странице'}
            </button>
            {region && <small>Выделено вручную · страница {region.page_no}</small>}
          </div>
          {drawing && (
            <div className="draw-field">
              <p>
                Выделите прямоугольник мышью или пальцем. С клавиатуры перейдите к области страницы.
                Стрелки перемещают рамку, Shift со стрелками меняет размер, Enter сохраняет выделение.
              </p>
              <PageCanvas
                data={base}
                selected={field}
                onSelect={() => {}}
                focusKey={0}
                draw={(value) => {
                  setRegion(value)
                  setDrawing(false)
                  areaButton.current?.focus()
                }}
              />
            </div>
          )}
          {invalid && (
            <div role="alert" className="alert error">
              {invalid}
            </div>
          )}
        </div>
        <footer className="modal-actions">
          <button type="button" className="button plain" disabled={busy} onClick={cancel}>
            Отмена
          </button>
          <button
            className="button primary"
            type="submit"
            disabled={busy || stale || !actual || !current.allowed_actions.includes('correct_field')}
          >
            {busy ? 'Сохраняем…' : 'Сохранить исправление'}
          </button>
        </footer>
      </form>
    </Modal>
  )
}

export function FieldEditor({
  data,
  field,
  save,
  onSource,
  readOnly,
}: {
  data: InvoiceView
  field: Field
  save: Save
  onSource: (page: number) => void
  readOnly: boolean
}) {
  const [editor, setEditor] = useState<InvoiceView>()
  const [error, setError] = useState<unknown>()
  const [saving, setSaving] = useState(false)
  const lock = useRef(false)
  const review = field.review
  const isNum = isMoney(field.field_type) || ['qty', 'vat_rate'].includes(field.field_type)
  const confirmable = field.verification === 'unreviewed' && field.effective_value != null
  async function confirm() {
    if (lock.current) return
    lock.current = true
    setSaving(true)
    setError(null)
    try {
      const updated = await api.confirm(data, field.id)
      const price = updated.check?.findings.some(
        (f) => f.code === 'PRICE_MISMATCH' && f.field_id === field.id,
      )
      save(
        updated,
        price
          ? 'Цифра подтверждена. Изменение цены ещё не согласовано'
          : 'Прочтение подтверждено. Сверка пересчитана.',
      )
    } catch (e) {
      setError(e)
    } finally {
      setSaving(false)
      lock.current = false
    }
  }
  return (
    <div className="field-editor">
      <div className="reading">
        <div className="read-value">
          <small>Исходный текст</small>
          <span>{field.raw_text ?? 'Не найден'}</span>
        </div>
        <div className="read-value">
          <small>Текущее значение</small>
          <strong>{display(field.field_type, field.effective_value, data.invoice?.currency)}</strong>
        </div>
        {[...new Set(field.evidence.map((e) => e.page_no))].map((page) => (
          <button className="link" key={page} onClick={() => onSource(page)}>
            <Focus />
            На странице {page}
          </button>
        ))}
      </div>
      {field.evidence.some((ref) => ref.engine === 'ocr') && (
        <small>Рамка OCR может включать подпись или всю строку.</small>
      )}
      {review?.origin === 'manual' && <small>Введено вручную</small>}
      {field.verification !== 'unreviewed' && (
        <p className="reviewed">
          <CheckCheck />
          {field.verification === 'confirmed' ? 'Прочтение подтверждено' : 'Исправлено по оригиналу'}
        </p>
      )}
      {review && (
        <p className="note">
          {review.actor} · {when(review.at)}
          {review.reason ? ' · ' + review.reason : ''}
        </p>
      )}
      {isUncertain(field) && (
        <p className="note">
          {field.field_type === 'fragment'
            ? 'Сверьте фрагмент с оригиналом. Запросите исправленную версию счёта, если структура неясна.'
            : field.status === 'missing'
              ? 'Введите значение по оригиналу.'
              : field.reasons.includes('RASTER_REVIEW_REQUIRED')
                ? 'Цифры со скана или фото нужно сверить с оригиналом. Подтвердите значение или исправьте его.'
                : 'Сверьте значение с источником.'}{' '}
          {field.alternatives.length ? 'Другие варианты — ' + field.alternatives.join(', ') : ''}
        </p>
      )}
      <ErrorBox error={error} />
      {!readOnly && (
        <div className="row field-actions">
          {data.allowed_actions.includes('correct_field') && (
            <button className="button" disabled={saving} onClick={() => setEditor(data)}>
              <PencilLine />
              Исправить
            </button>
          )}
          {data.allowed_actions.includes('confirm_field') && confirmable && (
            <button className="button confirm" disabled={saving} onClick={confirm}>
              <Check />
              {isNum ? 'Цифра прочитана верно' : 'Прочитано верно'}
            </button>
          )}
        </div>
      )}
      {editor && (
        <CorrectionDialog
          base={editor}
          field={editor.fields.find((f) => f.id === field.id) ?? field}
          save={save}
          close={() => setEditor(undefined)}
        />
      )}
      {(field.engine === 'ocr' || !!field.reasons.length) && (
        <details className="reasons">
          <summary>
            <ChevronDown />
            Как прочитано поле
          </summary>
          <p>
            {field.engine === 'text'
              ? 'Текстовый слой'
              : field.engine === 'none'
                ? 'Источник не найден'
                : 'Распознавание изображения'}
            {field.confidence != null ? ' · оценка движка ' + field.confidence.toFixed(2) : ''}
          </p>
          {field.reasons.map((reason) => (
            <p key={reason}>{readReason[reason] ?? reason}</p>
          ))}
          {field.confidence != null && (
            <small>Оценка движка не показывает вероятность верного чтения.</small>
          )}
        </details>
      )}
    </div>
  )
}

const readReason: Record<string, string> = {
  RASTER_REVIEW_REQUIRED:
    'Обязательная проверка по оригиналу для чисел с изображения, независимо от оценки движка.',
  TABLE_FRAGMENT: 'Часть таблицы не удалось отнести к позиции.',
  FIELD_MISSING: 'Поле не найдено.',
  LOW_CONFIDENCE: 'Низкая уверенность распознавания.',
  INVALID_FORMAT: 'Проверьте формат значения.',
  BROKEN_TEXT: 'Символы в текстовом слое повреждены.',
  MIXED_SCRIPT: 'В одном слове есть и кириллические, и латинские буквы.',
  SOURCE_CONFLICT:
    'Текст PDF и распознавание изображения расходятся. Сравните оба варианта с оригиналом.',
  MULTIPLE_CANDIDATES: 'Найдено несколько вариантов значения.',
  NO_EVIDENCE: 'Не удалось определить область на странице.',
}
