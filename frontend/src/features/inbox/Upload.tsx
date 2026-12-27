import { useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowRight, FileText, CheckCircle2, AlertCircle } from 'lucide-react'
import { api, ApiError, type Types } from '../../api/client'
import { Modal, Busy, ErrorBox, Dropzone } from '../../components/ui'
import { useWorkspace } from '../../app/context'

type Props = { onClose: () => void; onBatch: (batch: Types['Batch']) => void }
export function Upload({ onClose, onBatch }: Props) {
  const { actor } = useWorkspace()
  const [stage, setStage] = useState<Types['Batch']>()
  const [error, setError] = useState<unknown>()
  const [files, setFiles] = useState<File[]>([])
  const [busy, setBusy] = useState(false)
  const guard = useRef(false)
  const key = useRef('')
  async function upload(selected: File[], retry = false) {
    if (guard.current || !selected.length) return
    if (selected.length > 10) {
      setError(new ApiError(413, { code: 'LIMIT', message: 'Выберите не более 10 файлов' }))
      return
    }
    if (!retry) key.current = crypto.randomUUID()
    setBusy(true)
    setError(null)
    guard.current = true
    setFiles(selected)
    try {
      const batch = await api.createInvoices(selected, key.current)
      setStage(batch)
      onBatch(batch)
    } catch (e) {
      setError(e)
    } finally {
      setBusy(false)
      guard.current = false
    }
  }
  return (
    <Modal locked={busy} onClose={onClose} title={stage ? 'Результат загрузки' : 'Загрузка счетов'}>
      <div className="modal-body stack">
        {stage ? (
          <>
            {stage.items.map((item) => (
              <div key={item.item_id} className="file-result">
                {item.error ? (
                  <AlertCircle className="danger-text" />
                ) : (
                  <CheckCircle2 className="ok-text" />
                )}
                <div>
                  <strong>{item.filename}</strong>
                  <p>
                    {item.error?.message ?? (item.existing ? 'Уже загружен' : 'Передан на обработку')}
                  </p>
                </div>
                {item.invoice_id && (
                  <Link className="link" to={'/invoices/' + item.invoice_id}>
                    Открыть
                    <ArrowRight />
                  </Link>
                )}
              </div>
            ))}
          </>
        ) : busy ? (
          <>
            <Busy text="Загружаем документы…" />
            {files.map((f, i) => (
              <div className="file-hint" key={i}>
                <FileText />
                {f.name}
              </div>
            ))}
          </>
        ) : (
          <>
            {actor.profile === 'demo' && (
              <div className="alert warning">Для деморежима используйте только учебные документы.</div>
            )}
            <Dropzone
              label="Выбрать счета"
              multiple
              detail="PDF, JPG или PNG · до 20 МБ каждый"
              accept=".pdf,.png,.jpg,.jpeg"
              onFiles={(files) => void upload(files)}
            />
            <p className="muted note">
              До 10 файлов за раз и 20 страниц в каждом. Ход обработки можно посмотреть во входящих.
            </p>
            <ErrorBox
              error={error}
              retry={error && !(error instanceof ApiError) ? () => void upload(files, true) : undefined}
            />
          </>
        )}
      </div>
      <footer className="modal-actions">
        {stage && (
          <button
            className="button"
            onClick={() => {
              setStage(undefined)
              setFiles([])
            }}
          >
            Загрузить ещё
          </button>
        )}
        <button className={'button ' + (stage ? 'primary' : '')} onClick={onClose} disabled={busy}>
          {stage ? 'К списку' : 'Отмена'}
        </button>
      </footer>
    </Modal>
  )
}
