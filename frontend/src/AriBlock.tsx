import { lazy, Suspense, useEffect, useState } from 'react'
import { ErrorBoundary } from './ErrorBoundary'
import { COLD_C } from './HealthAdvice'
import { getAri } from './monitoring-api'
import type { Ari } from './monitoring-api'

const AriChart = lazy(() => import('./AriChart').then(module => ({ default: module.AriChart })))
const short = (date: string) => date.slice(8, 10) + '.' + date.slice(5, 7)
const range = (week: { week_start: string; week_end: string }) => `${short(week.week_start)}–${short(week.week_end)}`
const decimal = (value: number) => value.toLocaleString('uk-UA', { maximumFractionDigits: 1 })
const PHC = 'https://phc.org.ua/kontrol-zakhvoryuvan/inshi-infekciyni-zakhvoryuvannya/zakhvoryuvanist-na-grip-ta-grvi-v-ukraini'
const WHO_FLU = 'https://www.who.int/news-room/fact-sheets/detail/influenza-(seasonal)'
const TIPS = [
  'Найкраща профілактика грипу — щорічна вакцинація; щепитися можна впродовж усього сезону.',
  'Часто мийте руки з милом і не торкайтеся очей, носа та рота немитими руками.',
  'Часто провітрюйте приміщення та обмежте відвідування людних місць.',
  'Прикривайте ніс і рот одноразовою серветкою під час кашлю чи чхання й одразу викидайте її.',
  'Захворіли — залишайтеся вдома й за перших симптомів звертайтеся до лікаря.',
]

// Its own request and state: a failure here must leave the HRI page untouched.
export function AriBlock() {
  const [ari, setAri] = useState<Ari | null>(null)
  const [status, setStatus] = useState<'loading' | 'ready' | 'failed' | 'absent'>('loading')
  useEffect(() => {
    const controller = new AbortController()
    getAri(controller.signal).then(value => { if (!controller.signal.aborted) { setAri(value); setStatus('ready') } })
      // 404: this backend has no ARI endpoint yet, so there is nothing to show.
      .catch((error: Error) => { if (!controller.signal.aborted) setStatus(error.cause === 404 ? 'absent' : 'failed') })
    return () => controller.abort()
  }, [])
  if (status === 'absent') return null
  const latest = ari?.weeks[ari.weeks.length - 1]
  const previous = ari?.weeks[ari.weeks.length - 2]
  const withWeather = ari?.forecast_with_weather
  const temperature = latest?.temp_mean_c
  const hasTemperature = !!ari?.weeks.some(week => week.temp_mean_c != null)
  const advise = !!latest && !!previous && latest.rate_per_100k > previous.rate_per_100k && temperature != null && temperature <= COLD_C
  return <section className="panel" aria-labelledby="ari-title"><div className="panel-heading"><div><h2 id="ari-title">ГРВІ і погода</h2><p>Випадків за тиждень на 100 000 населення по всій країні, не особистий ризик</p></div></div><div className="panel-body">
    <p aria-live="polite">{status === 'loading' ? 'Завантажуємо дані про ГРВІ…' : status === 'failed' && 'Дані про ГРВІ зараз недоступні; розрахунок HRI вище працює.'}</p>
    {ari && latest && <>
      <p>Останній опублікований тиждень {range(latest)}: <strong>{latest.rate_per_100k.toFixed(0)}</strong> на 100 000{temperature != null && `, середня температура ${decimal(temperature)} °C`}.</p>
      <p>{ari.forecast ? <>Прогноз нейромережі на {range(ari.forecast)}{withWeather && ' без погоди'}: <strong>{ari.forecast.rate_per_100k.toFixed(0)}</strong>{withWeather && <>, з погодою: <strong>{withWeather.rate_per_100k.toFixed(0)}</strong></>} на 100 000.</> : 'Прогноз зараз недоступний; показано лише фактичні дані.'}</p>
      {withWeather === null && ari.forecast && <p>Прогноз із погодою зараз недоступний.</p>}
      <ErrorBoundary><Suspense fallback={<p>Завантаження графіка…</p>}><AriChart ari={ari} /></Suspense></ErrorBoundary>
      <details><summary>Значення по тижнях</summary><div className="table-scroll" tabIndex={0} role="region" aria-label="Тижневі значення ГРВІ"><table><thead><tr><th scope="col">Тиждень</th><th scope="col">На 100 000</th>{hasTemperature && <th scope="col">Темп., °C</th>}</tr></thead><tbody>
        {ari.weeks.map(week => <tr key={week.week_start}><th scope="row">{range(week)}</th><td>{week.rate_per_100k.toFixed(0)}</td>{hasTemperature && <td>{week.temp_mean_c == null ? '—' : decimal(week.temp_mean_c)}</td>}</tr>)}
      </tbody></table></div></details>
      <p className="data-caption">{withWeather && ari.errors
        ? `На тестах ${ari.errors.model_with_weather >= ari.errors.model ? 'погода поки не підвищила точність' : 'помилка з погодою була меншою'}: середня помилка з погодою ${decimal(ari.errors.model_with_weather)}, без неї ${decimal(ari.errors.model)}, «як минулого тижня» ${decimal(ari.errors.last_published_week)} на 100 000. Спільний графік не означає, що погода спричиняє хвороби. Це не діагноз.`
        : 'Прогноз рахується за захворюваністю попередніх тижнів, не за погодою. Це не діагноз.'}</p>
      {advise && <section className="health-advice" aria-labelledby="ari-advice"><h3 id="ari-advice">Як уберегтися від ГРВІ та грипу</h3>
        <p className="data-caption">Захворюваність росте, а тиждень був холодний. Загальні поради, не медичний діагноз; поради щодо холоду — у «Порадах для здоров’я» після розрахунку HRI.</p>
        <ul>{TIPS.map(tip => <li key={tip}>{tip}</li>)}</ul>
        <p className="data-caption">Джерела: <a href={PHC} target="_blank" rel="noreferrer">Центр громадського здоров’я: грип та ГРВІ</a> · <a href={WHO_FLU} target="_blank" rel="noreferrer">ВООЗ: сезонний грип</a></p>
      </section>}
      <p className="data-caption">{ari.data_mode === 'live' ? 'Дані отримано ' : 'Збережена копія даних від '}{new Date(ari.data_retrieved_at).toLocaleDateString('uk-UA')}. Випадки: <a href={ari.attribution_url} target="_blank" rel="noreferrer">ВООЗ FluID (дані Центру громадського здоров’я України)</a>.{hasTemperature && <> Температура{ari.weather?.data_mode === 'snapshot' && ' (збережена копія)'}: <a href="https://open-meteo.com/" target="_blank" rel="noreferrer">Open-Meteo.com</a> (CC BY 4.0), 6 великих міст, зважено за населенням.</>}</p>
    </>}
  </div></section>
}
