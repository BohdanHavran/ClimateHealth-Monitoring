import { Component } from 'react'
import type { ReactNode } from 'react'

// Catches a lazy chunk that no longer loads (a deploy replaced it, or the network dropped).
// React keeps a rejected lazy() rejected, so only a page reload recovers it.
export class ErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  render() {
    if (!this.state.failed) return this.props.children
    return <div className="state error" role="alert">
      Не вдалося завантажити цю частину сторінки. Можливо, сайт щойно оновили або зник зв’язок. Оновіть сторінку.
      <button type="button" className="secondary" onClick={() => window.location.reload()}>Оновити сторінку</button>
    </div>
  }
}
