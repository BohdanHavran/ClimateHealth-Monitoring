import { useEffect, useRef, useState } from 'react'
import { getForecast } from './monitoring-api'
import type { ClimateInputs, Forecast, Place } from './monitoring-api'
import { PlaceSearch } from './PlaceSearch'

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
  function select(value: Place) { controller.current?.abort(); setPlace(value); setForecast(null); setError(''); setLoading(false) }
  async function load() {
    controller.current?.abort()
    const active = new AbortController(); controller.current = active
    setLoading(true); setError(''); setForecast(null)
    try { const value = await getForecast(place, active.signal); if (!active.signal.aborted) setForecast(value) }
    catch (e) { if (!active.signal.aborted) setError(e instanceof Error ? e.message : 'Прогноз недоступний.') }
    finally { if (!active.signal.aborted) setLoading(false) }
  }
  return <><div className="page-heading"><div><p className="eyebrow">НЕЙРОМЕРЕЖЕВИЙ ПРОГНОЗ</p><h1>Прогноз погоди та HRI</h1><p className="subtitle">Багатошаровий перцептрон прогнозує середньодобові умови на завтра; з них 27 нечітких правил обчислюють HRI.</p></div></div>
    <section className="provenance"><strong>Прогнозується погода, а не здоров’я</strong><p>Мережа навчена на архівних модельних даних Open-Meteo для міст України. HRI не є медично підтвердженою ймовірністю захворювання.</p></section>
    <section className="panel"><div className="panel-heading"><div><h2>Місце прогнозу</h2><p>Пошук у довіднику населених пунктів MySQL</p></div></div><div className="panel-body"><PlaceSearch onSelect={select} />
      <div className="selected-place"><span><strong>{place.name}</strong><small>{place.lat.toFixed(4)}, {place.lon.toFixed(4)}</small></span><button onClick={load} disabled={loading}>{loading ? 'Обчислення…' : 'Отримати прогноз'}</button></div>
      {loading && <p role="status">Отримуємо добову історію та виконуємо прогноз…</p>}
      {error && <p role="alert" className="inline-error">{error}</p>}</div></section>
    {forecast && <>
      <section className="panel result-panel" aria-label="Прогноз на добу"><div className="panel-heading"><div><h2>Прогноз на {day(forecast.target_date)}</h2><p>Модель {forecast.model_version} · середньодобові значення (UTC)</p></div></div><div className="panel-body">
        <div className="metric-grid">{columns.map(c => <div key={c.key}><span>{c.label}</span><strong>{forecast.values[c.key].toFixed(c.digits)} <small>{c.unit}</small></strong></div>)}</div>
        <p>HRI за прогнозованими умовами</p><output className="hri-number" aria-label="Прогнозний індекс HRI">{forecast.hri.hri.toFixed(3)}</output><meter min="0" max="1" value={forecast.hri.hri} aria-label="Шкала прогнозного HRI" /><div className="meter-labels"><span>0</span><span>1</span></div>
        {forecast.hri_interval ? <p>Інтервал невизначеності: <strong>{forecast.hri_interval.low.toFixed(3)} – {forecast.hri_interval.high.toFixed(3)}</strong> · номінальний рівень {Math.round(forecast.hri_interval.nominal_level * 100)} %. Покриття {(forecast.hri_interval.test_coverage * 100).toFixed(1)} % виміряне на архівних даних тестового періоду; для оперативних даних, за якими зроблено цей прогноз, його не перевіряли. Це не медична оцінка.</p> : <p>Інтервал невизначеності для цієї моделі не відкалібрований.</p>}
        {forecast.hri.clipped &&<p className="quality-note">Частину прогнозованих значень обрізано до області визначення нечіткої моделі.</p>}
      </div></section>
      <section className="panel"><div className="panel-heading"><div><h2>Вхідні дані моделі та прогноз</h2><p>Сім останніх повних діб за даними Open-Meteo</p></div></div><div className="panel-body table-scroll"><table><thead><tr><th scope="col">Доба</th>{columns.map(c => <th scope="col" key={c.key}>{c.label}, {c.unit}</th>)}</tr></thead><tbody>
        {forecast.history.map(row => <tr key={row.date}><th scope="row">{day(row.date)}</th>{columns.map(c => <td key={c.key}>{row[c.key].toFixed(c.digits)}</td>)}</tr>)}
        <tr><th scope="row">{day(forecast.target_date)} · прогноз</th>{columns.map(c => <td key={c.key}><strong>{forecast.values[c.key].toFixed(c.digits)}</strong></td>)}</tr></tbody></table></div></section>
      <section className="panel"><div className="panel-heading"><div><h2>Точність на відкладеному періоді</h2><p>Середня абсолютна похибка (MAE); менше означає краще</p></div></div><div className="panel-body table-scroll"><table><thead><tr><th scope="col">Метод</th>{columns.map(c => <th scope="col" key={c.key}>{c.label}, {c.unit}</th>)}</tr></thead><tbody>
        {([['mlp', 'Нейромережа (MLP)'], ['persistence', 'Останнє відоме значення']] as const).map(([method, label]) => <tr key={method}><th scope="row">{label}</th>{columns.map(c => <td key={c.key}>{forecast.test_mae[method][c.key].toFixed(2)}</td>)}</tr>)}</tbody></table>
        <p className="data-caption"><a href="https://open-meteo.com/" target="_blank" rel="noreferrer">Weather data by Open-Meteo.com</a> · <a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noreferrer">CC BY 4.0</a></p></div></section>
    </>}
  </>
}
