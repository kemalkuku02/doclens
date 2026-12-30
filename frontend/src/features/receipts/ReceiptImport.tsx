import { useState } from 'react'
import { Check, Download, FileSpreadsheet } from 'lucide-react'
import { api, ApiError, type Types } from '../../api/client'
import { Busy, Dropzone, ErrorBox, Modal } from '../../components/ui'
import { receiptTime, when } from '../../app/format'
import { useStockCommand, type StockProps } from './useStockCommand'

export function ReceiptImport({ balance, onComplete, onClose }: StockProps) {
  const [preview, setPreview] = useState<Types['ReceiptPreview']>()
  const [name, setName] = useState('')
  const { busy, error, setError, run, stale } = useStockCommand()
  function read(files: File[]) {
    const [file] = files
    if (!file || files.length !== 1 || !file.name.toLowerCase().endsWith('.xlsx')) {
      setError(new ApiError(422, { code: 'FORMAT', message: 'Выберите одну приёмку в формате XLSX' }))
      return
    }
    void run(null, async () => {
      const next = await api.previewReceipt(file, balance.order_id)
      if (
        next.order_version_id !== balance.order_version_id ||
        next.ledger_revision !== balance.ledger_revision
      ) {
        throw new ApiError(409, {
          code: 'STALE_ALLOCATION',
          message: 'Заказ или остатки изменились. Обновите страницу и заново проверьте приёмку.',
        })
      }
      setPreview(next)
      setName(file.name)
    })
  }
  function save() {
    if (!preview) return
    void run(preview.preview_id, async (key) => {
      const receipt = await api.commitReceipt(preview, key)
      onComplete('Проведена приёмка ' + receipt.receipt_number + ' по заказу № ' + balance.order_number)
    })
  }
  return (
    <Modal
      locked={busy}
      title={preview ? 'Предпросмотр приёмки' : 'Загрузка приёмки'}
      wide={!!preview}
      onClose={onClose}
    >
      <div className="modal-body stack">
        <div>
          <h3>
            Заказ № {balance.order_number} · {balance.supplier_name}
          </h3>
          <p className="note muted">
            Код поставщика {balance.supplier_id} · Версия заказа {balance.revision}
          </p>
        </div>
        {preview ? (
          <>
            <div className="file-hint">
              <FileSpreadsheet />
              {name}
            </div>
            <div className="split">
              <h3>
                Приёмка {preview.receipt_number} от {receiptTime(preview)}
              </h3>
              <span className="muted note">
                Срез на {when(preview.as_of)} · Подтвердите до {when(preview.expires_at)}
              </span>
            </div>
            <div
              className="table-scroll preview-table"
              role="region"
              aria-label="Строки приёмки"
              tabIndex={0}
            >
              <table>
                <thead>
                  <tr>
                    <th>Строка XLSX</th>
                    <th>Артикул</th>
                    <th>Наименование в заказе</th>
                    <th className="right">Получено</th>
                  </tr>
                </thead>
                <tbody>
                  {preview.lines.map((line) => (
                    <tr key={line.source_row}>
                      <td>{line.source_row}</td>
                      <td>{line.sku}</td>
                      <td>{line.name}</td>
                      <td className="right strong">
                        {line.qty} {line.unit}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="note muted">
              {preview.time_precision === 'instant'
                ? 'Для очерёдности партий используется точное время из накладной.'
                : 'Дата в файле указана с точностью до дня. Для очерёдности партий используется начало суток в зоне ' +
                  preview.source_timezone +
                  '.'}{' '}
              Остаток изменится после проведения всех строк.
            </p>
          </>
        ) : (
          <>
            <p>
              Одна накладная на файл. Номер заказа и код поставщика должны совпадать с выбранным
              заказом.
            </p>
            {busy ? (
              <Busy text="Проверяем приёмку…" />
            ) : (
              !stale && (
                <Dropzone
                  onFiles={read}
                  label="Выбрать файл приёмки"
                  accept=".xlsx"
                  detail="XLSX до 20 МБ · до 1 000 позиций"
                />
              )
            )}
            <a className="link" href="/api/v1/imports/receipts/template" download>
              <Download />
              Скачать шаблон приёмки
            </a>
            <p className="note muted">
              Заполните лист Receipt. Укажите дату текстом в формате ГГГГ-ММ-ДД или время с часовым
              поясом, например 2026-03-10T09:00:00+03:00. Количество в штуках укажите целым числом.
              Сохраните ведущие нули артикулов и номеров.
            </p>
          </>
        )}
        <ErrorBox error={error} />
      </div>
      <footer className="modal-actions">
        <button className="button plain" disabled={busy} onClick={onClose}>
          {stale ? 'Обновить остатки' : 'Отмена'}
        </button>
        {preview && !stale && (
          <>
            <button
              className="button"
              disabled={busy}
              onClick={() => {
                setPreview(undefined)
                setError(null)
              }}
            >
              Другой файл
            </button>
            <button className="button primary" disabled={busy} onClick={save}>
              <Check />
              {busy ? 'Проводим…' : 'Провести приёмку'}
            </button>
          </>
        )}
      </footer>
    </Modal>
  )
}
