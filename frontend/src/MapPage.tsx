import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { ErrorBoundary } from './ErrorBoundary'
import { calculateHri, getPlaces } from './monitoring-api'
import type { HriResult, Place, Weather } from './monitoring-api'
import type { Bounds } from './LeafletMap'
import { PlaceSearch } from './PlaceSearch'
import { WeatherPanel } from './WeatherPanel'
import { HealthAdvice } from './HealthAdvice'
import { HRI_HINT, hriLevel } from './HriScale'

const LeafletMap = lazy(() => import('./LeafletMap').then(module => ({ default: module.LeafletMap })))
const initialBounds = { south: 44, north: 53, west: 22, east: 41 }
// Leaflet може повторювати moveend з тими самими межами; новий об'єкт меж щоразу перезапускав би запит без кінця.
const sameBounds = (a: Bounds, b: Bounds) => a.south === b.south && a.north === b.north && a.west === b.west && a.east === b.east

export function MapPage() {
  const [queryBounds, setQueryBounds] = useState<Bounds>(initialBounds)
  const [places, setPlaces] = useState<Place[]>([])
  const [selected, setSelected] = useState<Place | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [tileError, setTileError] = useState(false)
  const [weather, setWeather] = useState<Weather | null>(null)
  const [hri, setHri] = useState<HriResult | null>(null)
  const [hriLoading, setHriLoading] = useState(false)
  const [hriError, setHriError] = useState('')
  const hriController = useRef<AbortController | null>(null)
  useEffect(() => {
    const controller = new AbortController()
    setLoading(true); setError('')
    getPlaces(queryBounds, controller.signal).then(rows => { if (!controller.signal.aborted) setPlaces(rows) })
      .catch(e => { if (!controller.signal.aborted) setError(e instanceof Error ? e.message : 'Карта недоступна.') })
      .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [queryBounds])
  useEffect(() => () => hriController.current?.abort(), [])
  function choose(place: Place) { hriController.current?.abort(); setSelected(place); setWeather(null); setHri(null); setHriError(''); setHriLoading(false) }
  async function analyze(weather: Weather) {
    setWeather(weather)
    hriController.current?.abort()
    const active = new AbortController(); hriController.current = active
    setHriLoading(true); setHriError(''); setHri(null)
    try { const result = await calculateHri({ avg_temp: weather.avg_temp, solar: weather.solar, humidity: weather.humidity }, active.signal); if (!active.signal.aborted) setHri(result) }
    catch (e) { if (!active.signal.aborted) setHriError(e instanceof Error ? e.message : 'HRI недоступний.') }
    finally { if (!active.signal.aborted) setHriLoading(false) }
  }
  return <><div className="page-heading"><div><p className="eyebrow">ГЕОГРАФІЧНИЙ МОНІТОРИНГ</p><h1>Інтерактивна карта</h1><p className="subtitle">Виберіть місто на карті, щоб побачити погоду зараз і HRI.</p></div></div>
    <section className="panel"><div className="panel-body"><PlaceSearch onSelect={choose} /><div className="map-toolbar"><span role="status">{loading ? 'Завантаження населених пунктів…' : `На карті ${places.length} міст; показано не всі населені пункти. Наведіть на точку, щоб побачити назву, або натисніть на неї. З клавіатури — відкрийте список міст під картою.`}</span></div>
      {error && <p role="alert" className="inline-error">{error}</p>}{!loading && !error && places.length === 0 && <p>У вибраній області даних немає. Змініть масштаб або знайдіть місто.</p>}
      {tileError && <p className="quality-note">Картографічний фон недоступний. Скористайтеся пошуком і списком населених пунктів.</p>}
      {selected && <p className="map-selection" role="status">Обрано: <strong>{selected.name}</strong> · {selected.lat.toFixed(4)}, {selected.lon.toFixed(4)} · погода й HRI під картою</p>}
      <ErrorBoundary><Suspense fallback={<p role="status">Завантаження картографічного модуля…</p>}><LeafletMap places={places} selected={selected} onSelect={choose} onBounds={next => setQueryBounds(previous => sameBounds(previous, next) ? previous : next)} onTileError={() => setTileError(true)} /></Suspense></ErrorBoundary>
      <details><summary>Список населених пунктів — {places.length} з відповіді</summary><ul className="place-results">{places.map(place => <li key={place.id}><button className="secondary" aria-pressed={place.id === selected?.id} onClick={() => choose(place)}>{place.name}<small>{place.lat.toFixed(4)}, {place.lon.toFixed(4)}</small></button></li>)}</ul></details>
    </div></section>
    {selected ? <><WeatherPanel key={selected.id} selectedPlace={selected} onWeather={analyze} />
      <section className="panel"><div className="panel-body"><h2>HRI для {selected.name}</h2>{!weather && !hriError && <p className="data-caption">HRI з’явиться, щойно завантажиться погода.</p>}{hriLoading && <p role="status">Рахуємо HRI…</p>}{hriError && <><p role="alert">{hriError}</p><button onClick={() => weather && analyze(weather)}>Повторити розрахунок</button></>}{hri && <><p className="map-hri-result">Індекс HRI: <strong>{hri.hri.toFixed(2)}</strong> · рівень {hriLevel(hri.hri)}{hri.clipped && ' · частина значень за межами, які враховує індекс'}. Не медичний діагноз.</p><p className="data-caption">{HRI_HINT}</p><HealthAdvice values={hri.inputs} hri={hri.hri} basis="За погодою зараз." /></>}</div></section></> : <p className="empty-hint">Виберіть маркер, місто зі списку або результат пошуку, щоб переглянути погоду та HRI.</p>}
  </>
}
