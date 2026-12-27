import { Component, type ReactNode } from 'react'
export class Boundary extends Component<{ children: ReactNode }, { error: boolean }> {
  state = { error: false }
  static getDerivedStateFromError() {
    return { error: true }
  }
  render() {
    return this.state.error ? (
      <main className="centered">
        <div className="panel stack">
          <h1>Не удалось открыть страницу</h1>
          <p>Обновите данные или вернитесь к входящим.</p>
          <a className="button primary" href="/inbox">
            Перейти во входящие
          </a>
        </div>
      </main>
    ) : (
      this.props.children
    )
  }
}
