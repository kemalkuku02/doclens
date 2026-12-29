import { useRef, useState } from 'react'
import { ApiError, type Types } from '../../api/client'

export type StockProps = {
  balance: Types['Balance']
  onClose: () => void
  onComplete: (message: string) => void
}

// Keep the reviewed revision and the same key after a lost response, even across a manual retry.
export function useStockCommand() {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>()
  const pending = useRef(false)
  const last = useRef({ data: '', key: '' })
  const stale =
    error instanceof ApiError &&
    [
      'STALE_ALLOCATION',
      'VERSION_CONFLICT',
      'PREVIEW_EXPIRED',
      'TIMEZONE_CHANGED',
      'ACTIVE_OBLIGATIONS',
      'MODE_CHANGE_REQUIRED',
      'SOURCE_CHANGED',
    ].includes(error.code)
  async function run(body: unknown, send: (key: string) => Promise<void>) {
    if (pending.current || stale) return
    pending.current = true
    setBusy(true)
    setError(null)
    const data = JSON.stringify(body)
    if (data !== last.current.data) last.current = { data, key: crypto.randomUUID() }
    try {
      await send(last.current.key)
    } catch (e) {
      setError(e)
    } finally {
      pending.current = false
      setBusy(false)
    }
  }
  return { error, setError, busy, stale, run }
}
