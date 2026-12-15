// Synthetic fixtures shaped by the ARI API contract; never real surveillance figures.
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { AriBlock } from './AriBlock'
import { HriPage } from './HriPage'
import { getAri } from './monitoring-api'

vi.mock('./AriChart', () => ({ AriChart: () => <div>Тестовий графік</div> }))
afterEach(() => vi.unstubAllGlobals())

const week = (week_start: string, week_end: string, rate_per_100k: number, temp_mean_c: number | null = 1.8) => ({ week_start, week_end, cases: 1000, population: 34000000, rate_per_100k, temp_mean_c })
const data = {
  weeks: [week('2026-11-23', '2026-11-29', 334.17), week('2026-11-30', '2026-12-06', 351.99)],
  latest_week_start: '2026-11-30',
  forecast: { week_start: '2026-12-14', week_end: '2026-12-20', rate_per_100k: 360.4, horizon_weeks: 2, model_version: 'ari-mlp-v1+test', naive_baseline_rate_per_100k: 351.99 },
  forecast_unavailable_reason: null, weather_in_model: false,
  forecast_with_weather: { week_start: '2026-12-14', week_end: '2026-12-20', rate_per_100k: 381.2, weather_in_model: true }, forecast_with_weather_unavailable_reason: null,
  backtest: { mae_per_100k: { model: 34.5, model_with_weather: 39.19, last_published_week: 53.75 } },
  weather: { data_mode: 'live', retrieved_at: '2026-12-15T01:30:00+00:00' }, data_mode: 'live', data_retrieved_at: '2026-12-15T09:25:00+00:00', medical_prediction: false,
}
const meta = { source: 'WHO FluID', attribution_url: 'https://www.who.int/test-outputs' }
const ok = (value: unknown, m: unknown = meta) => ({ ok: true, status: 200, json: async () => ({ data: value, meta: m }) })
const serve = (response: unknown) => vi.stubGlobal('fetch', vi.fn(async () => response))

describe('ARI block', () => {
  it('shows latest week, both dated forecasts, the accuracy line, data date and sources', async () => {
    serve(ok(data)); render(<AriBlock />)
    const region = await screen.findByRole('region', { name: 'ГРВІ і погода' })
    await waitFor(() => expect(region).toHaveTextContent('30.11–06.12: 352 на 100 000'))
    expect(region).toHaveTextContent('14.12–20.12 без погоди: 360, з погодою: 381 на 100 000')
    expect(region).toHaveTextContent('1,8 °C')
    expect(region).toHaveTextContent('погода поки не підвищила точність')
    expect(region).toHaveTextContent('з погодою 39,2, без неї 34,5, «як минулого тижня» 53,8')
    expect(screen.getByRole('link', { name: /Open-Meteo/ })).toHaveAttribute('href', 'https://open-meteo.com/')
    expect(region).toHaveTextContent('Дані отримано 15.12.2026')
    expect(region).toHaveTextContent('не діагноз')
    expect(region).not.toHaveTextContent('наступний тиждень')
    expect(screen.getByRole('link', { name: /ВООЗ FluID/ })).toHaveAttribute('href', meta.attribution_url)
    expect(screen.getByRole('table', { hidden: true })).toHaveTextContent('334')
    expect(await screen.findByText('Тестовий графік')).toBeInTheDocument()
  })
  it('works without the weather forecast, temperature and backtest fields', async () => {
    const weeks = data.weeks.map(row => ({ ...row, temp_mean_c: undefined }))
    serve(ok({ ...data, weeks, forecast_with_weather: undefined, backtest: undefined, weather: undefined })); render(<AriBlock />)
    const region = await screen.findByRole('region', { name: 'ГРВІ і погода' })
    await waitFor(() => expect(region).toHaveTextContent('14.12–20.12: 360 на 100 000'))
    expect(region).toHaveTextContent('не за погодою')
    expect(region).not.toHaveTextContent('з погодою')
    expect(region).not.toHaveTextContent('°C')
    expect(screen.queryByRole('link', { name: /Open-Meteo/ })).not.toBeInTheDocument()
  })
  it('says the weather forecast is missing and marks a saved temperature copy', async () => {
    serve(ok({ ...data, forecast_with_weather: null, forecast_with_weather_unavailable_reason: 'weather_unavailable', weather: { data_mode: 'snapshot' } })); render(<AriBlock />)
    expect(await screen.findByText('Прогноз із погодою зараз недоступний.')).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'ГРВІ і погода' })).toHaveTextContent('Температура (збережена копія)')
  })
  it('gives ARVI advice with sources only when cases rise in a cold week', async () => {
    const title = 'Як уберегтися від ГРВІ та грипу'
    serve(ok(data)); const first = render(<AriBlock />)
    expect(await screen.findByRole('heading', { name: title })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Центр громадського здоров’я: грип та ГРВІ/ })).toHaveAttribute('href', expect.stringContaining('https://phc.org.ua/'))
    first.unmount()
    for (const weeks of [[week('2026-11-23', '2026-11-29', 360), week('2026-11-30', '2026-12-06', 351)], [data.weeks[0], week('2026-11-30', '2026-12-06', 351.99, 12)]]) {
      serve(ok({ ...data, weeks })); const view = render(<AriBlock />)
      await screen.findByText(/Останній опублікований тиждень/)
      expect(screen.queryByRole('heading', { name: title })).not.toBeInTheDocument()
      view.unmount()
    }
  })
  it('keeps actual values when the forecast is unavailable and marks a saved copy', async () => {
    serve(ok({ ...data, forecast: null, forecast_unavailable_reason: 'insufficient_history', forecast_with_weather: null, data_mode: 'snapshot' })); render(<AriBlock />)
    expect(await screen.findByText(/Прогноз зараз недоступний/)).toBeInTheDocument()
    expect(screen.getByText(/30\.11–06\.12: /)).toBeInTheDocument()
    expect(screen.getByText(/Збережена копія даних від 15\.12\.2026/)).toBeInTheDocument()
  })
  it('hides itself while the endpoint does not exist', async () => {
    serve({ ok: false, status: 404 }); const view = render(<AriBlock />)
    await waitFor(() => expect(view.container).toBeEmptyDOMElement())
  })
  it('leaves the HRI form working when the endpoint fails', async () => {
    const result = { hri: 0.5, inputs: { avg_temp: 20, solar: 180, humidity: 65 }, effective_inputs: { avg_temp: 20, solar: 180, humidity: 65 }, clipped: false, method: 'fuzzy_rules_27', medical_prediction: false }
    vi.stubGlobal('fetch', vi.fn(async (url: string) => url.includes('/health/ari') ? { ok: false, status: 503 } : ok(result)))
    render(<HriPage />)
    expect(await screen.findByText(/Дані про ГРВІ зараз недоступні/)).toBeInTheDocument()
    for (const [label, value] of [['Температура, °C', '20'], ['Радіація, W/m²', '180'], ['Вологість, %', '65']]) await userEvent.type(screen.getByLabelText(label), value)
    await userEvent.click(screen.getByRole('button', { name: 'Розрахувати HRI' }))
    expect(await screen.findByLabelText('Числовий індекс HRI')).toHaveTextContent('0.50')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })
  it('rejects a malformed or oversold payload', async () => {
    const bad = [
      ok({ ...data, weeks: [] }), ok({ ...data, weeks: [week('2026-11-30', '2026-12-06', Number.NaN)] }),
      ok({ ...data, weather_in_model: true }), ok({ ...data, medical_prediction: true }), ok({ ...data, data_retrieved_at: 'x' }),
      ok({ ...data, forecast: { week_start: '2026-12-14' } }), ok(data, { attribution_url: 'javascript:alert(1)' }),
      ok({ ...data, forecast_with_weather: { week_start: '2026-12-14' } }), ok({ ...data, weeks: [{ ...data.weeks[0], temp_mean_c: 'warm' }] }),
    ]
    for (const response of bad) {
      serve(response)
      await expect(getAri()).rejects.toThrow('Некоректні дані')
    }
  })
})

describe('ARI weekly series', () => {
  it('breaks the line at unpublished weeks and keeps the forecast as a separate point', async () => {
    const { weeklySeries } = await vi.importActual<typeof import('./AriChart')>('./AriChart')
    const series = weeklySeries({ ...data, weeks: [week('2026-11-09', '2026-11-15', 300, null), ...data.weeks] } as never)
    expect(series.starts).toEqual(['2026-11-09', '2026-11-16', '2026-11-23', '2026-11-30', '2026-12-07', '2026-12-14'])
    expect(series.actual).toEqual([300, null, 334.2, 352, null, null])
    expect(series.forecast).toEqual([null, null, null, null, null, 360.4])
    expect(series.withWeather).toEqual([null, null, null, null, null, 381.2])
    expect(series.temperature).toEqual([null, null, 1.8, 1.8, null, null])
  })
})
