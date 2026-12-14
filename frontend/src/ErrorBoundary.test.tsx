// A lazy chunk that fails to load, as after a deploy removes it; synthetic fixtures only.
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { lazy, Suspense } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { ErrorBoundary } from './ErrorBoundary'
import { HistoryPanel } from './HistoryPanel'
import { MapPage } from './MapPage'

// A throwing vi.mock factory breaks vitest itself, so the mocked components throw on render;
// the rejected import is covered by the first test.
const gone = vi.hoisted(() => () => { throw new Error('Failed to fetch dynamically imported module') })
vi.mock('./ForecastPage', () => ({ ForecastPage: gone }))
vi.mock('./ObservationChart', () => ({ ObservationChart: gone }))
vi.mock('./LeafletMap', () => ({ LeafletMap: gone }))

const row = { id: 1, year: 2026, month: 1, avg_temp: 3, solar_irradiance: null, humidity: 60, quality_issues: [] }
const answer = (body: unknown) => vi.fn().mockResolvedValue({ ok: true, json: async () => body })
const pending = () => vi.fn(() => new Promise(() => {}))

beforeEach(() => { vi.spyOn(console, 'error').mockImplementation(() => {}) })
afterEach(() => { vi.unstubAllGlobals(); window.location.hash = '' })

describe('Lazy chunk that fails to load', () => {
  it('catches a rejected dynamic import and reloads on request', async () => {
    const Missing = lazy(() => Promise.reject(new Error('Failed to fetch dynamically imported module')))
    render(<ErrorBoundary><Suspense fallback={null}><Missing /></Suspense></ErrorBoundary>)
    expect(await screen.findByRole('alert')).toHaveTextContent('Оновіть сторінку')
    const reload = vi.fn(); vi.stubGlobal('location', { reload })
    await userEvent.click(screen.getByRole('button', { name: 'Оновити сторінку' }))
    expect(reload).toHaveBeenCalledOnce()
  })
  it('clears the error when another page is opened', async () => {
    vi.stubGlobal('fetch', pending())
    window.location.hash = '#forecast'; render(<App />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Оновіть сторінку')
    window.location.hash = '#dashboard'
    await waitFor(() => expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Клімат у фокусі'))
    expect(screen.queryByRole('button', { name: 'Оновити сторінку' })).not.toBeInTheDocument()
  })
  it('keeps the archive table when only the chart is gone', async () => {
    vi.stubGlobal('fetch', answer({ data: [row], meta: { next_after_id: null } }))
    render(<HistoryPanel />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Оновіть сторінку')
    expect(screen.getByRole('table')).toBeInTheDocument()
  })
  it('keeps the place list when only the map module is gone', async () => {
    vi.stubGlobal('fetch', answer({ data: [], meta: {} }))
    render(<MapPage />)
    expect(await screen.findByRole('button', { name: 'Оновити сторінку' })).toBeInTheDocument()
    expect(screen.getByText(/Список населених пунктів/)).toBeInTheDocument()
  })
})
