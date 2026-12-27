import { useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { PlayCircle } from 'lucide-react'
import { api, ApiError, type Preview } from '../../api/client'
import { ErrorBox } from '../../components/ui'
import { OrderImport } from '../imports/OrderImport'

export function Example() {
  const cache = useQueryClient()
  const navigate = useNavigate()
  const [preview, setPreview] = useState<Preview>()
  const [error, setError] = useState<unknown>()
  const [busy, setBusy] = useState(false)
  const lock = useRef(false)
  const [imported, setImported] = useState(false)
  const invoice = useRef<File | undefined>(undefined)
  const key = useRef('')
  async function start() {
    if (lock.current) return
    lock.current = true
    setBusy(true)
    setError(undefined)
    try {
      const order = await api.example('order')
      const ready = await api.previewOrder(order)
      invoice.current = await api.example('invoice')
      setPreview(ready)
    } catch (e) {
      setError(e)
    } finally {
      lock.current = false
      setBusy(false)
    }
  }
  async function upload() {
    if (!invoice.current || lock.current) return
    lock.current = true
    setBusy(true)
    setError(undefined)
    setPreview(undefined)
    setImported(true)
    void cache.invalidateQueries({ queryKey: ['orders'] })
    try {
      if (!key.current) key.current = crypto.randomUUID()
      const batch = await api.createInvoices([invoice.current], key.current)
      const result = batch.items[0]
      if (result?.error) throw new ApiError(422, result.error)
      if (!result?.invoice_id) throw Error('Missing id')
      void cache.invalidateQueries({ queryKey: ['inbox'] })
      navigate('/invoices/' + result.invoice_id)
    } catch (e) {
      setError(e)
    } finally {
      lock.current = false
      setBusy(false)
    }
  }
  return (
    <div className="sample-action">
      <button className="link" disabled={busy} onClick={imported ? upload : start}>
        <PlayCircle />
        {busy ? 'Открываем…' : imported ? 'Повторить загрузку счёта' : 'Открыть учебный пример'}
      </button>
      <ErrorBox error={error} />
      {preview && (
        <OrderImport initial={preview} onClose={() => setPreview(undefined)} onComplete={upload} />
      )}
    </div>
  )
}
