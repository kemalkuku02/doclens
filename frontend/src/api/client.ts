import type { components } from './schema'

export type Types = components['schemas']
export type InvoiceView = Types['InvoiceView']
export type Order = Types['Order']
export type Preview = Types['ImportPreview']
export type Field = Types['Field']
export type Finding = Types['Finding']
export type Mode = Types['Mode']
export type Account = Types['Me']
type Commit = Types['CommitRequest'] & { preview_id: string; revision: number }
type Options = {
  method?: 'POST' | 'DELETE'
  body?: unknown
  revision?: number
  signal?: AbortSignal
  key?: string
}

export class ApiError extends Error {
  readonly code: string
  readonly details: Record<string, unknown>
  readonly requestId?: string
  constructor(
    readonly status: number,
    error: Types['ErrorInfo'],
    requestId?: string,
  ) {
    super(error.message)
    this.name = 'ApiError'
    this.code = error.code
    this.details = error.details ?? {}
    this.requestId = requestId
  }
}
export function message(e: unknown) {
  return e instanceof ApiError
    ? e.message
    : 'Сервис недоступен. Проверьте соединение и повторите попытку.'
}
function query(params: Record<string, string | number | null | undefined>) {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params))
    if (value != null && value !== '') search.set(key, String(value))
  return search.size ? '?' + search.toString() : ''
}

export class ApiClient {
  private csrf = ''
  clear() {
    this.csrf = ''
  }
  private async request<T>(path: string, options: Options = {}): Promise<T> {
    const { method, body, revision, signal } = options
    const headers = new Headers({ Accept: 'application/json' })
    const authenticated = Boolean(method && path !== '/sessions')
    if (authenticated) {
      headers.set('X-CSRF-Token', this.csrf)
      headers.set('Idempotency-Key', options.key ?? crypto.randomUUID())
      if (revision !== undefined) headers.set('If-Match', `"${revision}"`)
    }
    let payload: BodyInit | undefined
    if (body instanceof FormData) payload = body
    else if (body !== undefined) {
      headers.set('Content-Type', 'application/json')
      payload = JSON.stringify(body)
    }
    const run = () =>
      fetch('/api/v1' + path, {
        method: method ?? 'GET',
        body: payload,
        headers,
        credentials: 'same-origin',
        cache: 'no-store',
        signal,
      })
    let response: Response
    try {
      response = await run()
    } catch (error) {
      if (!authenticated || signal?.aborted) throw error
      window.dispatchEvent(new CustomEvent('doclens:retry'))
      response = await run()
    }
    if (!response.ok) {
      if (response.status === 401 && path !== '/sessions' && path !== '/me') {
        this.clear()
        window.dispatchEvent(new Event('doclens:expired'))
      }
      const error = (await response.json().catch(() => null)) as Types['RequestError'] | null
      throw new ApiError(
        response.status,
        error?.error ?? { code: 'HTTP_ERROR', message: 'Не удалось получить ответ сервиса' },
        response.headers.get('x-request-id') ?? undefined,
      )
    }
    return response.status === 204 ? (undefined as T) : (response.json() as Promise<T>)
  }
  profile = () => this.request<Types['Profile']>('/profile')
  async me() {
    const actor = await this.request<Account>('/me')
    this.csrf = actor.csrf
    return actor
  }
  async login(code?: string) {
    const session = await this.request<Types['Session']>('/sessions', {
      method: 'POST',
      body: { code },
    })
    this.csrf = session.csrf
    return this.me()
  }
  async logout() {
    await this.request<void>('/sessions/current', { method: 'DELETE' })
    this.clear()
  }
  listOrders = (q = '', offset = 0) =>
    this.request<Types['Orders']>('/orders' + query({ q, offset, limit: 100 }))
  getOrder = (id: string, version?: number) => this.request<Order>('/orders/' + id + query({ version }))
  suppliers = () => this.request<Types['Suppliers']>('/suppliers')
  async example(kind: 'order' | 'invoice') {
    const response = await fetch('/api/v1/demo/examples/' + kind, {
      credentials: 'same-origin',
      cache: 'no-store',
    })
    if (!response.ok) {
      const body = await response.json().catch(() => null)
      throw new ApiError(
        response.status,
        body?.error ?? { code: 'MISSING_EXAMPLE', message: 'Учебный комплект недоступен' },
      )
    }
    const blob = await response.blob()
    return new File([blob], kind === 'order' ? 'Пример-заказ.xlsx' : 'Пример-счёт.pdf', {
      type: blob.type,
    })
  }
  previewOrder(file: File, keepRepeated = false) {
    const body = new FormData()
    body.append('file', file)
    return this.request<Preview>(
      '/imports/orders/preview' + (keepRepeated ? '?keep_repeated=true' : ''),
      { method: 'POST', body },
    )
  }
  commitOrder({ preview_id, revision, ...body }: Commit, key?: string) {
    return this.request<Order>('/imports/' + preview_id + '/commit', {
      method: 'POST',
      body,
      revision: revision || undefined,
      key,
    })
  }
  balance = (id: string, as_of?: string, signal?: AbortSignal) =>
    this.request<Types['Balance']>('/orders/' + id + '/balance' + query({ as_of }), { signal })
  previewReceipt(file: File, order_id: string) {
    const body = new FormData()
    body.set('file', file)
    return this.request<Types['ReceiptPreview']>('/imports/receipts/preview' + query({ order_id }), {
      method: 'POST',
      body,
    })
  }
  commitReceipt = ({ preview_id, revision }: Types['ReceiptPreview'], key: string) =>
    this.request<Types['Receipt']>('/imports/' + preview_id + '/commit', {
      method: 'POST',
      body: { kind: 'receipts' },
      revision,
      key,
    })
  registerReturn = (revision: number, body: Types['ReturnRequest'], key: string) =>
    this.request<Types['Returned']>('/returns', { method: 'POST', body, revision, key })
  changeMode = (id: string, revision: number, body: Types['ModeReview'], key: string) =>
    this.request<Order>('/orders/' + id + '/mode', { method: 'POST', body, revision, key })
  createInvoices(files: File[], key?: string, ids?: string[]) {
    const body = new FormData()
    files.forEach((f, i) => {
      body.append('files[]', f)
      body.append('item_ids', ids?.[i] ?? String(i))
    })
    return this.request<Types['Batch']>('/invoices', { method: 'POST', body, key })
  }
  getInvoice = (id: string, signal?: AbortSignal) =>
    this.request<InvoiceView>('/invoices/' + id, { signal })
  invoices = (filters: Record<string, string | number | undefined | null> = {}) =>
    this.request<Types['Feed']>('/invoices' + query(filters))
  job = (id: string, signal?: AbortSignal) => this.request<Types['Job']>('/jobs/' + id, { signal })
  jobAction = (job: Types['Job'], action: 'retry' | 'cancel') =>
    this.request<Types['Job']>('/jobs/' + job.id + '/' + action, {
      method: 'POST',
      revision: job.revision,
      body: {},
    })
  getCheck = (id: string, signal?: AbortSignal) =>
    this.request<InvoiceView>('/checks/' + id, { signal })
  history = (id: string) => this.request<Types['History']>('/invoices/' + id + '/history')
  health = () => this.request<Record<string, boolean>>('/health/ready')
  linkOrder = (view: InvoiceView, body: Types['Selection']) => this.change(view, 'link-order', body)
  resolveDuplicate = (view: InvoiceView, body: Types['DuplicateResolution']) =>
    this.change(view, 'resolve-duplicate', body)
  linkLine = (view: InvoiceView, lineId: string, body: Types['LineLink']) =>
    this.change(view, 'lines/' + lineId + '/link', body)
  decide = (view: InvoiceView, body: Types['DecisionRequest']) => this.change(view, 'decisions', body)
  reverse = (view: InvoiceView, body: Types['ReverseRequest']) => this.change(view, 'reverse', body)
  draft = (id: string) =>
    this.request<Types['Draft']>('/checks/' + id + '/draft', { method: 'POST', body: {} })
  recheck = (view: InvoiceView, as_of?: string) => this.change(view, 'recheck', as_of ? { as_of } : {})
  confirm = (view: InvoiceView, id: string) => this.change(view, 'fields/' + id + '/confirm', {})
  correct = (view: InvoiceView, id: string, body: Types['Correction']) =>
    this.change(view, 'fields/' + id + '/correct', body)
  private change(view: InvoiceView, command: string, body: unknown) {
    return this.request<InvoiceView>('/invoices/' + view.invoice_id + '/' + command, {
      method: 'POST',
      revision: view.revision,
      body,
    })
  }
}
export const api = new ApiClient()
