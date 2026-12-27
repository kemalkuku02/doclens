import { useQuery } from '@tanstack/react-query'
import { CheckCircle2, AlertCircle, RefreshCw } from 'lucide-react'
import { api } from '../api/client'
import { Busy, ErrorBox } from '../components/ui'
import { useWorkspace } from './context'

export function Settings() {
  const { actor } = useWorkspace()
  const state = useQuery({ queryKey: ['health'], queryFn: api.health })
  const names: Record<string, string> = {
    database: 'База данных',
    volume: 'Хранилище документов',
    worker: 'Обработка счетов',
    migrations: 'Версия базы данных',
    ocr: 'Распознавание сканов',
  }
  return (
    <div className="page stack">
      <div className="page-heading">
        <h1>Настройки</h1>
        <button className="button" onClick={() => void state.refetch()}>
          <RefreshCw />
          Обновить
        </button>
      </div>
      <div className="settings-grid">
        <section className="panel stack">
          <h2>Рабочая среда</h2>
          <p>
            {actor.profile === 'demo'
              ? 'Деморежим · используйте только учебные данные'
              : actor.profile === 'local'
                ? 'Локальный режим'
                : 'Тестовый режим'}
          </p>
          <p>Оператор · {actor.login}</p>
          <p className="muted">
            Файлы, история и отчёты остаются на этом компьютере. Остановка сервиса сохраняет данные.
            Автоматическая отправка документов отключена.
          </p>
        </section>
        <section className="panel stack">
          <h2>Состояние сервисов</h2>
          {state.isPending && <Busy />}
          <ErrorBox error={state.error} />
          {state.data &&
            Object.entries(state.data).map(([name, ok]) => (
              <div key={name} className="split">
                <span>{names[name] ?? name}</span>
                <span className={'badge ' + (ok ? 'matched' : 'not_run')}>
                  {ok ? <CheckCircle2 /> : <AlertCircle />}
                  {ok ? 'Доступно' : 'Недоступно'}
                </span>
              </div>
            ))}
        </section>
      </div>
    </div>
  )
}
