import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { searchPlaces } from './monitoring-api'
import type { Place } from './monitoring-api'

export function PlaceSearch({ onSelect }: { onSelect: (place: Place) => void }) {
  const [query, setQuery] = useState('')
  const [rows, setRows] = useState<Place[] | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const controller = useRef<AbortController | null>(null)
  useEffect(() => () => controller.current?.abort(), [])
  async function search(event: FormEvent) {
    event.preventDefault()
    controller.current?.abort()
    const active = new AbortController(); controller.current = active
    setLoading(true); setError(''); setRows(null)
    try { const result = await searchPlaces(query.trim(), active.signal); if (!active.signal.aborted) setRows(result) }
    catch (e) { if (!active.signal.aborted) setError(e instanceof Error ? e.message : 'Пошук недоступний.') }
    finally { if (!active.signal.aborted) setLoading(false) }
  }
  return <div className="place-search"><form className="filter-bar" onSubmit={search}><label htmlFor="place-query">Населений пункт<input id="place-query" value={query} minLength={2} maxLength={100} required placeholder="Наприклад, Львів або Lviv" onChange={e => setQuery(e.target.value)} /></label><button disabled={loading || query.trim().length < 2}>Знайти місто</button></form>
    {query.trim().length === 1 && <p className="data-caption">Введіть щонайменше 2 літери.</p>}
    {loading && <p role="status">Шукаємо…</p>}
    {error && <p role="alert" className="inline-error">{error}</p>}
    {rows?.length === 0 && <p>Населених пунктів не знайдено. Перевірте назву або спробуйте інше написання.</p>}
    {rows && rows.length > 0 && <ul className="place-results">{rows.map(place => <li key={place.id}><button type="button" className="secondary" onClick={() => { controller.current?.abort(); setRows(null); onSelect(place) }}>{place.name}<small>{place.lat.toFixed(4)}, {place.lon.toFixed(4)}</small></button></li>)}</ul>}
  </div>
}

export function CoordinatesForm({ summary, action, onSubmit }: { summary: string; action: string; onSubmit: (place: Pick<Place, 'name' | 'lat' | 'lon'>) => void }) {
  const [coordinates, setCoordinates] = useState({ lat: '', lon: '' })
  const [error, setError] = useState('')
  function submit(event: FormEvent) {
    event.preventDefault()
    const lat = Number(coordinates.lat), lon = Number(coordinates.lon)
    if (!coordinates.lat.trim() || !coordinates.lon.trim() || !Number.isFinite(lat) || !Number.isFinite(lon) || lat < -90 || lat > 90 || lon < -180 || lon > 180) { setError('Перевірте широту та довготу.'); return }
    setError(''); onSubmit({ name: 'Введені координати', lat, lon })
  }
  return <details><summary>{summary}</summary><form className="filter-bar coordinates-form" onSubmit={submit} noValidate><label htmlFor="coord-lat">Широта, °<input id="coord-lat" type="number" step="any" min="-90" max="90" value={coordinates.lat} onChange={e => setCoordinates(v => ({ ...v, lat: e.target.value }))} /></label><label htmlFor="coord-lon">Довгота, °<input id="coord-lon" type="number" step="any" min="-180" max="180" value={coordinates.lon} onChange={e => setCoordinates(v => ({ ...v, lon: e.target.value }))} /></label><button>{action}</button></form>{error && <p role="alert" className="inline-error">{error}</p>}</details>
}
