import { useEffect, useRef, useState } from 'react'
import { getForecast } from './monitoring-api'
import type { ClimateInputs, Forecast, Place } from './monitoring-api'
import { CoordinatesForm, PlaceSearch } from './PlaceSearch'
import { HealthAdvice } from './HealthAdvice'
import { HriScale } from './HriScale'
import { WeekForecast } from './WeekForecast'

const columns: { key: keyof ClimateInputs; label: string; unit: string; digits: number }[] = [
  { key: 'avg_temp', label: 'Температура', unit: '°C', digits: 1 },
  { key: 'humidity', label: 'Вологість', unit: '%', digits: 0 },
  { key: 'solar', label: 'Радіація', unit: 'W/m²', digits: 0 },
]
const day = (value: string) => value.split('-').reverse().join('.')

export function ForecastPage() {
  const [place, setPlace] = useState<Pick<Place, 'name' | 'lat' | 'lon'>>({ name: 'Львів', lat: 49.8397, lon: 24.0297 })
  const [forecast, setForecast] = useState<Forecast | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const controller = useRef<AbortController | null>(null)
  useEffect(() => () => controller.current?.abort(), [])
  function select(value: Pick<Place, 'name' | 'lat' | 'lon'>) { controller.current?.abort(); setPlace(value); setForecast(null); setError(''); setLoading(false) }
  async function load() {
    controller.current?.abort()
    const active = new AbortController(); controller.current = active
    setLoading(true); setError(''); setForecast(null)
    try { const value = await getForecast(place, active.signal); if (!active.signal.aborted) setForecast(value) }
    catch (e) { if (!active.signal.aborted) setError(e instanceof Error ? e.message : 'Прогноз недоступний.') }
    finally { if (!active.signal.aborted) setLoading(false) }
  }
  return <><div className="page-heading"><div><p className="eyebrow">ПРОГНОЗ НА ЗАВТРА</p><h1>Прогноз погоди та HRI</h1><p className="subtitle">Середня температура, вологість і радіація на завтра та індекс погодного ризику HRI для вибраного міста.</p></div></div>
    <section className="provenance"><strong>Прогнозується погода, а не здоров’я</strong><p>Прогноз робить нейромережа, навчена на погоді міст України за минулі роки. HRI не є медично підтвердженою ймовірністю захворювання.</p></section>
    <section className="panel"><div className="panel-heading"><div><h2>Місце прогнозу</h2><p>Знайдіть населений пункт в Україні</p></div></div><div className="panel-body"><PlaceSearch onSelect={select} /><CoordinatesForm summary="Прогноз за координатами" action="Вибрати координати" onSubmit={select} />
      <div className="selected-place"><span><strong>{place.name}</strong><small>{place.lat.toFixed(4)}, {place.lon.toFixed(4)}</small></span><button onClick={load} disabled={loading}>{loading ? 'Обчислення…' : 'Отримати прогноз'}</button></div>
      {loading && <p role="status">Рахуємо прогноз…</p>}
      {error && <p role="alert" className="inline-error">{error}</p>}</div></section>
    {forecast && <>
      <section className="panel result-panel" aria-label="Прогноз на добу"><div className="panel-heading"><div><h2>Прогноз на {day(forecast.target_date)}</h2><p>Середні значення за добу</p></div></div><div className="panel-body">
        <div className="metric-grid">{columns.map(c => <div key={c.key}><span>{c.label}</span><strong>{forecast.values[c.key].toFixed(c.digits)} <small>{c.unit}</small></strong></div>)}</div>
        <p>HRI за прогнозом на завтра</p><HriScale value={forecast.hri.hri} label="Прогнозний індекс HRI" />
        {forecast.hri.clipped &&<p className="quality-note">Частина прогнозованих значень виходить за межі, які враховує індекс, тому для HRI взято найближчі допустимі.</p>}
        <HealthAdvice values={forecast.values} hri={forecast.hri.hri} basis="За прогнозованими середніми значеннями на добу." />
      </div></section>
      <WeekForecast place={place} />
      <section className="panel"><div className="panel-heading"><div><h2>Погода за останній тиждень і прогноз</h2><p>Дані Open-Meteo</p></div></div><div className="panel-body table-scroll"><table><thead><tr><th scope="col">Доба</th>{columns.map(c => <th scope="col" key={c.key}>{c.label}, {c.unit}</th>)}</tr></thead><tbody>
        {forecast.history.map(row => <tr key={row.date}><th scope="row">{day(row.date)}</th>{columns.map(c => <td key={c.key}>{row[c.key].toFixed(c.digits)}</td>)}</tr>)}
        <tr><th scope="row">{day(forecast.target_date)} · прогноз</th>{columns.map(c => <td key={c.key}><strong>{forecast.values[c.key].toFixed(c.digits)}</strong></td>)}</tr></tbody></table></div></section>
      <section className="panel"><div className="panel-body"><details><summary>Для дослідника: модель, невизначеність і точність</summary>
        <p>Модель {forecast.model_version} (багатошаровий перцептрон); середньодобові значення за UTC. HRI рахують 27 нечітких правил.</p>
        {forecast.hri_interval ? <p>Інтервал невизначеності HRI: <strong>{forecast.hri_interval.low.toFixed(3)} – {forecast.hri_interval.high.toFixed(3)}</strong> · номінальний рівень {Math.round(forecast.hri_interval.nominal_level * 100)} %. Покриття {(forecast.hri_interval.test_coverage * 100).toFixed(1)} % виміряне на архівних даних тестового періоду; для оперативних даних, за якими зроблено цей прогноз, його не перевіряли.</p> : <p>Інтервал невизначеності для цієї моделі не відкалібрований.</p>}
        <p>Точність на відкладеному періоді: середня абсолютна похибка (MAE), менше означає краще.</p><div className="table-scroll"><table><thead><tr><th scope="col">Метод</th>{columns.map(c => <th scope="col" key={c.key}>{c.label}, {c.unit}</th>)}</tr></thead><tbody>
        {([['mlp', 'Нейромережа (MLP)'], ['persistence', 'Останнє відоме значення']] as const).map(([method, label]) => <tr key={method}><th scope="row">{label}</th>{columns.map(c => <td key={c.key}>{forecast.test_mae[method][c.key].toFixed(2)}</td>)}</tr>)}</tbody></table></div></details>
        <p className="data-caption"><a href="https://open-meteo.com/" target="_blank" rel="noreferrer">Weather data by Open-Meteo.com</a> · <a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noreferrer">CC BY 4.0</a></p></div></section>
    </>}
  </>
}
