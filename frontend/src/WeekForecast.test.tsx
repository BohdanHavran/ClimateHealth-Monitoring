// Synthetic fixtures shaped by the week-API contract; never real forecasts.
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ForecastPage } from './ForecastPage'
import { getWeekForecast } from './monitoring-api'

vi.mock('./WeekChart', () => ({ WeekChart: () => <div>Тестовий графік</div> }))
afterEach(() => vi.unstubAllGlobals())

const values = { avg_temp: -1.3, humidity: 84, solar: 28 }
const hri = { hri: 0.125, clipped: true, inputs: values, effective_inputs: values, method: 'fuzzy_rules_27', medical_prediction: false }
const mae = { mlp: values, persistence: values }
const past = Array.from({ length: 7 }, (_, i) => ({ ...values, date: `2026-12-${String(8 + i).padStart(2, '0')}` }))
const next = { model_version: 'weather-mlp-v3+test', target_date: '2026-12-16', values, history: past, hri, hri_interval: null, test_mae: mae, medical_prediction: false }
const days = Array.from({ length: 7 }, (_, i) => ({ day: i + 1, target_date: `2026-12-${16 + i}`, values, hri, hri_interval: i === 6 ? null : { low: 0.01, high: 0.23, nominal_level: 0.9, test_coverage: 0.9 } }))
const week = { history: past, days, medical_prediction: false }
const ok = (data: unknown) => ({ ok: true, json: async () => ({ data }) })
const serve = (weekResponse: unknown) => vi.stubGlobal('fetch', vi.fn(async (url: string) => url.includes('/forecast/week') ? weekResponse : ok(next)))
const open = async () => { render(<ForecastPage />); await userEvent.click(screen.getByRole('button', { name: 'Отримати прогноз' })) }

describe('7-day risk forecast', () => {
  it('shows seven days with HRI level, range and an honest accuracy note', async () => {
    serve(ok(week)); await open()
    const rows = within(await screen.findByRole('table', { name: /Прогноз ризику на 7 днів/ })).getAllByRole('row')
    expect(rows).toHaveLength(8)
    expect(rows[1]).toHaveTextContent(/16\.12.*завтра.*-1\.3.*84.*28.*0\.13 · низький.*0\.01–0\.23/)
    expect(rows[7]).toHaveTextContent('—')
    expect(screen.getByText(/Що далі день, то менша точність/)).toHaveTextContent('Не медичний діагноз')
    expect(await screen.findByText('Тестовий графік')).toBeInTheDocument()
    expect(screen.getAllByRole('region', { name: 'Поради для здоров’я' })).toHaveLength(1)
  })
  it('keeps tomorrow’s forecast when the week endpoint is absent', async () => {
    serve({ ok: false, status: 404 }); await open()
    expect(await screen.findByText(/Прогноз на 7 днів поки недоступний/)).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Прогноз на добу' })).toHaveTextContent('-1.3')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })
  it('rejects a malformed week', async () => {
    for (const bad of [{ ...week, days: days.slice(1) }, { ...week, days: [...days].reverse() }, { ...week, history: [] }, { ...week, medical_prediction: true }]) {
      serve(ok(bad))
      await expect(getWeekForecast({ lat: 49, lon: 24 })).rejects.toThrow('Некоректний')
    }
  })
})
