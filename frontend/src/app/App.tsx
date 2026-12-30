import { lazy, Suspense, useEffect, useState } from 'react'
import { Link, NavLink, Navigate, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { QueryClient, QueryClientProvider, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertCircle,
  ArrowRight,
  CheckCircle2,
  ClipboardList,
  Inbox as InboxIcon,
  LogOut,
  Settings2,
  X,
} from 'lucide-react'
import { api, ApiError, type Account } from '../api/client'
import { Brand, Busy, ErrorBox } from '../components/ui'
import { Inbox } from '../features/inbox/Inbox'
import { OrderImport } from '../features/imports/OrderImport'
import { Orders } from '../features/imports/Orders'
import { Settings } from './Settings'
import { WorkspaceContext } from './context'

const Stock = lazy(() => import('../features/receipts/Stock').then(({ Stock }) => ({ default: Stock })))
const History = lazy(() =>
  import('../features/history/History').then(({ History }) => ({ default: History })),
)
const Review = lazy(() =>
  import('../features/review/Review').then(({ Review }) => ({ default: Review })),
)

function Home() {
  const cache = useQueryClient()
  const [signedOut, setSignedOut] = useState(false)
  const session = useQuery({
    queryKey: ['session'],
    staleTime: Infinity,
    retry: false,
    queryFn: async () => {
      const { profile, has_session } = await api.profile()
      if (has_session === false)
        return { profile, actor: profile === 'demo' && !signedOut ? await api.login() : null }
      try {
        return { actor: await api.me(), profile }
      } catch (e) {
        if (!(e instanceof ApiError) || e.status !== 401) throw e
        return { profile, actor: profile === 'demo' && !signedOut ? await api.login() : null }
      }
    },
  })
  const [error, setError] = useState<unknown>()
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    function expired() {
      setSignedOut(true)
      api.clear()
      const current = cache.getQueryData<{ profile: Account['profile'] }>(['session'])
      cache.setQueryData(['session'], { actor: null, profile: current?.profile ?? 'local' })
      cache.removeQueries({ predicate: (q) => q.queryKey[0] !== 'session' })
      cache.getMutationCache().clear()
      setError(new ApiError(401, { code: 'EXPIRED', message: 'Сессия истекла. Войдите повторно.' }))
    }
    const validate = async () => {
      if (!cache.getQueryData<{ actor: Account | null }>(['session'])?.actor) return
      try {
        await api.me()
      } catch (e) {
        if (e instanceof ApiError && [401, 403].includes(e.status)) expired()
      }
    }
    const timer = window.setInterval(validate, 60_000)
    window.addEventListener('focus', validate)
    window.addEventListener('doclens:expired', expired)
    return () => {
      clearInterval(timer)
      window.removeEventListener('focus', validate)
      window.removeEventListener('doclens:expired', expired)
    }
  }, [cache])
  if (session.isPending)
    return (
      <main className="centered">
        <Busy text="Открываем DocLens…" />
      </main>
    )
  if (session.error)
    return (
      <main className="centered">
        <div className="stack">
          <Brand />
          <ErrorBox error={session.error} retry={() => void session.refetch()} />
        </div>
      </main>
    )
  const { actor, profile } = session.data
  if (actor)
    return (
      <Workspace
        actor={actor}
        logout={async () => {
          await api.logout()
          setSignedOut(true)
          cache.removeQueries({ predicate: (q) => q.queryKey[0] !== 'session' })
          cache.setQueryData(['session'], { actor: null, profile })
        }}
      />
    )
  const demo = profile === 'demo'
  return (
    <main className="centered access">
      <form
        className="login stack"
        onSubmit={async (e) => {
          e.preventDefault()
          if (busy) return
          const code = String(new FormData(e.currentTarget).get('code') ?? '').trim()
          setBusy(true)
          setError(null)
          try {
            const next = await api.login(demo ? undefined : code)
            setSignedOut(false)
            cache.setQueryData(['session'], { actor: next, profile: next.profile })
          } catch (e) {
            setError(e)
          } finally {
            setBusy(false)
          }
        }}
      >
        <Brand />
        <h1>{demo ? 'Учебная среда' : 'Вход оператора'}</h1>
        {demo ? (
          <p>Для знакомства с DocLens используйте только учебные документы.</p>
        ) : (
          <>
            <label className="control">
              Одноразовый код
              <input
                name="code"
                type="password"
                autoComplete="one-time-code"
                maxLength={128}
                required
              />
            </label>
            <p className="note muted">Получите код в терминале на этом компьютере.</p>
            <code>python scripts/dev.py login --profile {profile}</code>
          </>
        )}
        <ErrorBox error={error} />
        <button className="button primary" disabled={busy}>
          {busy ? 'Входим…' : demo ? 'Войти в демо' : 'Войти'}
          <ArrowRight />
        </button>
      </form>
    </main>
  )
}

function Workspace({ actor, logout }: { actor: Account; logout: () => Promise<void> }) {
  const cache = useQueryClient()
  const location = useLocation()
  const navigate = useNavigate()
  const [toast, setToast] = useState('')
  const [importing, setImporting] = useState(false)
  const [error, setError] = useState<unknown>()
  useEffect(() => {
    if (!toast) return
    const t = setTimeout(() => setToast(''), 5500)
    return () => clearTimeout(t)
  }, [toast])
  useEffect(() => {
    const retry = () => setToast('Связь прервалась. Проверяем результат…')
    window.addEventListener('doclens:retry', retry)
    return () => window.removeEventListener('doclens:retry', retry)
  }, [])
  useEffect(() => {
    window.scrollTo?.({ top: 0 })
    document.title =
      (location.pathname.startsWith('/orders')
        ? 'Заказы'
        : location.pathname.startsWith('/checks')
          ? 'Снимок сверки'
          : location.pathname.startsWith('/invoices')
            ? 'Проверка счёта'
            : location.pathname === '/settings'
              ? 'Настройки'
              : 'Входящие') + ' · DocLens'
  }, [location.pathname])
  return (
    <WorkspaceContext.Provider
      value={{ actor, notify: setToast, importOrder: () => setImporting(true) }}
    >
      <a className="skip" href="#main">
        К содержимому
      </a>
      <header className="shell">
        <div className="shell-inner">
          <Link aria-label="DocLens, входящие" to="/inbox">
            <Brand />
          </Link>
          <nav aria-label="Основное меню">
            <NavLink to="/inbox">
              <InboxIcon />
              Входящие
            </NavLink>
            <NavLink to="/orders">
              <ClipboardList />
              Заказы
            </NavLink>
          </nav>
          <div className="shell-tools">
            {actor.profile === 'demo' && (
              <span className="demo">
                <span />
                Деморежим
              </span>
            )}
            {actor.profile === 'test' && <span className="demo">Тест</span>}
            <NavLink className="icon-btn" to="/settings" aria-label="Настройки" title="Настройки">
              <Settings2 />
            </NavLink>
            <span className="profile-name">
              <span className="avatar">{actor.login.slice(0, 1).toUpperCase()}</span>
              {actor.login === 'operator' ? 'Оператор' : actor.login}
            </span>
            <button
              className="icon-btn"
              title="Выйти"
              aria-label="Выйти"
              onClick={() => void logout().catch(setError)}
            >
              <LogOut />
            </button>
          </div>
        </div>
      </header>
      <main id="main" tabIndex={-1}>
        <ErrorBox error={error} />
        <Suspense fallback={<Busy text="Открываем страницу…" />}>
          <Routes>
            <Route path="/" element={<Navigate to="/inbox" replace />} />
            <Route path="/inbox" element={<Inbox />} />
            <Route path="/orders" element={<Orders />} />
            <Route path="/orders/:id/receipts" element={<Stock />} />
            <Route path="/settings" element={<Settings />} />
            <Route path="/invoices/:id" element={<Review />} />
            <Route path="/invoices/:id/history" element={<History />} />
            <Route path="/checks/:id" element={<Review snapshot />} />
            <Route
              path="*"
              element={
                <div className="centered">
                  <div className="stack">
                    <AlertCircle />
                    <h1>Страница не найдена</h1>
                    <Link to="/inbox" className="link">
                      Вернуться во входящие
                    </Link>
                  </div>
                </div>
              }
            />
          </Routes>
        </Suspense>
      </main>
      {importing && (
        <OrderImport
          onClose={() => setImporting(false)}
          onComplete={(order) => {
            setImporting(false)
            void cache.invalidateQueries({ queryKey: ['orders'] })
            void cache.invalidateQueries({ queryKey: ['invoice'] })
            setToast('Заказ № ' + order.number + ' сохранён. Версия ' + order.version_no)
            if (order.mode === 'three_way') navigate('/orders/' + order.order_id + '/receipts')
            else if (location.pathname === '/orders') navigate('/orders', { replace: true })
          }}
        />
      )}
      <div className="toast-region" role="status" aria-live="polite">
        {toast && (
          <div className="toast">
            <CheckCircle2 />
            {toast}
            <button className="icon-btn" onClick={() => setToast('')} aria-label="Скрыть сообщение">
              <X />
            </button>
          </div>
        )}
      </div>
    </WorkspaceContext.Provider>
  )
}

export function App() {
  const [client] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: { retry: false, staleTime: 15000, refetchOnWindowFocus: true },
          mutations: { retry: false },
        },
      }),
  )
  return (
    <QueryClientProvider client={client}>
      <Home />
    </QueryClientProvider>
  )
}
