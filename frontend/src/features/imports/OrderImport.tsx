import { useRef, useState } from 'react'
import { Check, Download, FileSpreadsheet, LoaderCircle } from 'lucide-react'
import { api, ApiError, type Order, type Preview, type Types } from '../../api/client'
import { Busy, Dropzone, ErrorBox, Modal } from '../../components/ui'
import { day, money } from '../../app/format'

type Props = { initial?: Preview; onClose: () => void; onComplete: (order: Order) => void }
export function OrderImport({ initial, onClose, onComplete }: Props) {
  const [preview, setPreview] = useState<Preview | undefined>(initial)
  const [error, setError] = useState<unknown>()
  const [busy, setBusy] = useState<'read' | 'commit' | null>(null)
  const [mode, setMode] = useState<Types['Mode']>(initial?.previous?.mode ?? 'two_way')
  const [basis, setBasis] = useState<Types['CommitRequest']['payment_basis']>(
    initial?.previous?.payment_basis ?? 'unknown',
  )
  const unsupported =
    mode === 'three_way' && (basis !== 'on_receipt' || !!preview?.repeated_skus?.length)
  const [filename, setFilename] = useState(initial ? 'Учебный заказ' : '')
  const lock = useRef(false)
  const key = useRef('')
  const [repeatedFile, repeat] = useState<File>()
  async function read(files: File[], keepRepeated = false) {
    repeat(undefined)
    if (lock.current) return
    const [file] = files
    if (!file || files.length !== 1 || !file.name.toLowerCase().endsWith('.xlsx')) {
      setError(new ApiError(422, { code: 'FORMAT', message: 'Выберите один заказ в формате XLSX' }))
      return
    }
    setBusy('read')
    lock.current = true
    setError(null)
    try {
      const result = keepRepeated ? await api.previewOrder(file, true) : await api.previewOrder(file)
      setFilename(file.name)
      setPreview(result)
      setMode(result.previous?.mode ?? 'two_way')
      setBasis(result.previous?.payment_basis ?? 'unknown')
      key.current = crypto.randomUUID()
    } catch (e) {
      if (e instanceof ApiError && e.code === 'REPEATED_SKU') repeat(file)
      setError(e)
    } finally {
      lock.current = false
      setBusy(null)
    }
  }
  async function commit() {
    if (!preview || unsupported || lock.current) return
    lock.current = true
    setBusy('commit')
    setError(null)
    try {
      if (!key.current) key.current = crypto.randomUUID()
      const order = await api.commitOrder(
        {
          preview_id: preview.preview_id,
          revision: preview.revision,
          mode,
          payment_basis: basis,
        },
        key.current,
      )
      onComplete(order)
    } catch (e) {
      setError(e)
      lock.current = false
      setBusy(null)
    }
  }
  return (
    <Modal
      title={preview ? 'Предпросмотр заказа' : 'Импорт заказа'}
      locked={!!busy}
      onClose={onClose}
      wide={!!preview}
    >
      <div className="modal-body stack">
        {!preview ? (
          <>
            <p>Загрузите один заказ из Excel. Перед сохранением вы сможете проверить все позиции.</p>
            {busy ? (
              <Busy text="Проверяем файл…" />
            ) : (
              <Dropzone
                onFiles={read}
                accept=".xlsx"
                label="Выбрать файл заказа"
                detail="XLSX до 20 МБ · до 1 000 позиций"
              />
            )}
            <a className="link" download href="/api/v1/imports/orders/template">
              <Download />
              Скачать шаблон XLSX
            </a>
            <p className="muted note">
              Цены и суммы укажите текстом с двумя знаками после точки, без формул. Для количества
              используйте целое число.
            </p>
          </>
        ) : (
          <>
            <div className="file-hint">
              <FileSpreadsheet /> {filename}
            </div>
            {!!preview.repeated_skus?.length && (
              <p className="alert warning">
                Повторяются артикулы {preview.repeated_skus.join(', ')}. При сверке выберите строки
                вручную. Складская сверка для этого заказа недоступна.
              </p>
            )}
            {initial && (
              <p className="note">
                После подтверждения откроется учебный счёт. Выберите этот заказ для сверки.
              </p>
            )}
            <div className="split">
              <div>
                <h3>
                  Заказ № {preview.number} от {day(preview.date)}
                </h3>
                <div>{preview.supplier_name}</div>
                <p className="muted">ИНН {preview.supplier_inn}</p>
              </div>
              <div className="right">
                <strong className="sum">{money(preview.total)}</strong>
                <p className="muted">
                  {preview.vat_included ? 'Включая НДС ' + money(preview.vat_total) : 'Без НДС'}
                </p>
              </div>
            </div>
            {preview.previous && (
              <div className="alert warning">
                Будет сохранена версия {preview.proposed_version}. Прежний итог{' '}
                {money(preview.previous.total)}. Проверьте выделенные изменения.
              </div>
            )}
            <div
              className="table-scroll preview-table"
              tabIndex={0}
              role="region"
              aria-label="Позиции заказа"
            >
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
                  {preview.lines.map((line) => {
                    const repeated =
                      preview.repeated_skus?.includes(line.sku ?? '') ||
                      (preview.previous?.lines.filter((l) => l.sku === line.sku).length ?? 0) > 1
                    const prev = repeated
                      ? undefined
                      : preview.previous?.lines.find((l) => l.sku === line.sku)
                    return (
                      <tr
                        key={line.source_row}
                        className={
                          preview.previous &&
                          (!prev ||
                            prev.price !== line.price ||
                            prev.qty !== line.qty ||
                            prev.name !== line.name)
                            ? 'changed'
                            : ''
                        }
                      >
                        <td>{line.sku}</td>
                        <td>
                          {line.name}
                          {repeated ? ' · Проверьте вручную' : !prev && preview.previous && ' · Новая'}
                        </td>
                        <td className="right">
                          {prev && prev.qty !== line.qty && <del>{prev.qty}</del>}
                          {line.qty} {line.unit}
                        </td>
                        <td className="right">
                          {prev && prev.price !== line.price && <del>{money(prev.price)}</del>}
                          {money(line.price)}
                        </td>
                        <td className="right">{money(line.line_total)}</td>
                      </tr>
                    )
                  })}
                  {preview.previous?.lines
                    .filter((l) => !preview.lines.some((n) => n.sku === l.sku))
                    .map((l) => (
                      <tr key={l.line_id} className="changed">
                        <td>{l.sku}</td>
                        <td colSpan={4}>Исключена позиция {l.name}</td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
            <div className="split">
              <label className="control">
                Режим сверки
                <select
                  disabled={!!busy || !!preview.previous}
                  value={mode}
                  onChange={(event) => {
                    setMode(event.target.value as Types['Mode'])
                    key.current = crypto.randomUUID()
                  }}
                >
                  <option value="two_way">С заказом</option>
                  <option disabled={!!preview.repeated_skus?.length} value="three_way">
                    С заказом и приёмкой
                  </option>
                </select>
              </label>
              <label className="control">
                Условие оплаты
                <select
                  disabled={!!busy}
                  value={basis}
                  onChange={(e) => {
                    setBasis(e.target.value as typeof basis)
                    key.current = crypto.randomUUID()
                  }}
                >
                  <option value="unknown">Не указано</option>
                  <option value="on_receipt">По факту приёмки</option>
                  <option value="prepaid">Предоплата</option>
                </select>
              </label>
            </div>
            {mode === 'three_way' && basis !== 'on_receipt' ? (
              <p className="alert warning" role="alert">
                Для сверки со складом нужна оплата по факту приёмки. Проверьте условия заказа.
              </p>
            ) : (
              <p className="note muted">
                {mode === 'two_way'
                  ? 'Проверяем весь заказ без учёта приёмок.'
                  : 'После импорта добавьте приёмки. Частичные счета допустимы в пределах остатков.'}
                {preview.previous &&
                  ' Режим меняется отдельно в разделе «Приёмки и остатки» после сверки обязательств.'}
              </p>
            )}
          </>
        )}
        <ErrorBox error={error} />
        {repeatedFile && (
          <div className="stack">
            <p>
              Если позиции действительно отдельные, сохраните их для ручного сопоставления по оригиналу.
            </p>
            <button className="button" onClick={() => void read([repeatedFile], true)}>
              Сохранить отдельными строками
            </button>
          </div>
        )}
      </div>
      <footer className="modal-actions">
        {preview ? (
          <>
            <button
              disabled={!!busy}
              className="button plain"
              onClick={() => {
                if (initial) {
                  onClose()
                  return
                }
                setPreview(undefined)
                setError(null)
              }}
            >
              {initial ? 'Отмена' : 'Другой файл'}
            </button>
            <button className="button primary" disabled={!!busy || unsupported} onClick={commit}>
              {busy ? <LoaderCircle className="spin" /> : <Check />}
              {busy ? 'Сохраняем…' : 'Подтвердить импорт'}
            </button>
          </>
        ) : (
          <button className="button" disabled={!!busy} onClick={onClose}>
            Отмена
          </button>
        )}
      </footer>
    </Modal>
  )
}
