import { lazy, Suspense, useEffect, useState } from 'react'
import { ErrorBoundary } from './ErrorBoundary'
import { hriLevel } from './HriScale'
import { getWeekForecast } from './monitoring-api'
import type { Place, WeekForecast as Week } from './monitoring-api'

const WeekChart = lazy(() => import('./WeekChart').then(module => ({ default: module.WeekChart })))
const dayLabel = new Intl.DateTimeFormat('uk-UA', { weekday: 'short', day: '2-digit', month: '2-digit', timeZone: 'UTC' })

// Its own request and state: a failure here must leave tomorrow's forecast untouched.
export function WeekForecast({ place }: { place: Pick<Place, 'lat' | 'lon'> }) {
  const [week, setWeek] = useState<Week | null>(null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    const controller = new AbortController()
    setWeek(null); setFailed(false)
    getWeekForecast(place, controller.signal).then(value => { if (!controller.signal.aborted) setWeek(value) })
      .catch(() => { if (!controller.signal.aborted) setFailed(true) })
    return () => controller.abort()
  }, [place])
  return <section className="panel"><div className="panel-heading"><div><h2 id="week-title">Прогноз ризику на 7 днів</h2><p>Середні значення за добу та HRI</p></div></div><div className="panel-body">
    <p aria-live="polite">{failed ? 'Прогноз на 7 днів поки недоступний; прогноз на завтра вище чинний.' : !week && 'Рахуємо прогноз на 7 днів…'}</p>
    {week && <>
      <ErrorBoundary><Suspense fallback={<p>Завантаження графіка…</p>}><WeekChart week={week} /></Suspense></ErrorBoundary>
      <div className="table-scroll" tabIndex={0} role="region" aria-label="Таблиця на 7 днів, прокручується горизонтально"><table aria-labelledby="week-title"><thead><tr><th scope="col">Доба</th><th scope="col">Темп., °C</th><th scope="col">Волог., %</th><th scope="col">Рад., W/m²</th><th scope="col">HRI · рівень</th><th scope="col">Діапазон</th></tr></thead><tbody>
        {week.days.map(row => <tr key={row.target_date}><th scope="row">{dayLabel.format(new Date(row.target_date))}{row.day === 1 && ' · завтра'}</th><td>{row.values.avg_temp.toFixed(1)}</td><td>{row.values.humidity.toFixed(0)}</td><td>{row.values.solar.toFixed(0)}</td><td><strong>{row.hri.hri.toFixed(2)}</strong> · {hriLevel(row.hri.hri)}</td><td>{row.hri_interval ? `${row.hri_interval.low.toFixed(2)}–${row.hri_interval.high.toFixed(2)}` : '—'}</td></tr>)}
      </tbody></table></div>
      <p className="quality-note">Що далі день, то менша точність; для 5–7 днів прогноз температури й радіації лише трохи кращий за звичайну сезонну погоду. Не медичний прогноз.</p>
      <p className="data-caption">Діапазон — номінальний 90 % інтервал за тестовими даними. Вужчий діапазон на дальші дні не означає точнішого прогнозу: узимку HRI мало змінюється.</p>
    </>}
  </div></section>
}
