import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { calculateHri } from './monitoring-api'
import type { HriResult, Weather } from './monitoring-api'
import { WeatherPanel } from './WeatherPanel'
import { HealthAdvice } from './HealthAdvice'
import { HriScale } from './HriScale'
import { AriBlock } from './AriBlock'

export function HriPage() {
  const [values, setValues] = useState({ avg_temp: '', solar: '', humidity: '' })
  const [result, setResult] = useState<HriResult | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [invalidFields, setInvalidFields] = useState<string[]>([])
  const [origin, setOrigin] = useState('Ручне введення')
  const controller = useRef<AbortController | null>(null)
  useEffect(() => () => controller.current?.abort(), [])
  const fields = [
    // model — межі, які враховують нечіткі правила (climate_health/fuzzy.py clamp_inputs); поза ними бекенд обрізає значення.
    { key: 'avg_temp' as const, label: 'Температура, °C', min: -100, max: 70, model: [-5, 35] },
    { key: 'solar' as const, label: 'Радіація, W/m²', min: 0, max: 1600, model: [60, 300] },
    { key: 'humidity' as const, label: 'Вологість, %', min: 0, max: 100, model: [30, 100] },
  ]
  function resetResult() { controller.current?.abort(); setResult(null); setError(''); setInvalidFields([]); setLoading(false) }
  function fromWeather(weather: Weather) {
    resetResult(); setValues({ avg_temp: String(weather.avg_temp), solar: String(weather.solar), humidity: String(weather.humidity) })
    setOrigin(`погода Open-Meteo на ${new Date(weather.data_time).toLocaleString('uk-UA')}`)
  }
  async function calculate(event: FormEvent) {
    event.preventDefault(); resetResult()
    const numbers = { avg_temp: Number(values.avg_temp), solar: Number(values.solar), humidity: Number(values.humidity) }
    const invalid = fields.filter(f => values[f.key].trim() === '' || !Number.isFinite(numbers[f.key]) || numbers[f.key] < f.min || numbers[f.key] > f.max).map(f => f.key)
    if (invalid.length) { setInvalidFields(invalid); setError('Перевірте числові значення та допустимі межі.'); document.getElementById('hri-' + invalid[0])?.focus(); return }
    const active = new AbortController(); controller.current = active
    setLoading(true)
    try { const value = await calculateHri(numbers, active.signal); if (!active.signal.aborted) setResult(value) }
    catch (e) { if (!active.signal.aborted) setError(e instanceof Error ? e.message : 'Розрахунок недоступний.') }
    finally { if (!active.signal.aborted) setLoading(false) }
  }
  return <><div className="page-heading"><div><p className="eyebrow">ІНДЕКС ПОГОДНОГО РИЗИКУ</p><h1>Розрахунок HRI</h1><p className="subtitle">Введіть температуру, вологість і радіацію або візьміть поточну погоду свого міста.</p></div></div>
    <section className="provenance"><strong>Погодний ризик для вашого здоров’я</strong><p>HRI показує погодний ризик від спеки, сонця й вологості, а поради підказують, як берегтися, зокрема й у холод. Це не медичний діагноз, не ймовірність захворювання і не підстава для лікування.</p></section>
    <WeatherPanel onWeather={fromWeather} />
    <div className="hri-layout"><section className="panel"><div className="panel-heading"><div><h2>Параметри розрахунку</h2><p>Погода вибраного міста підставиться сама, або заповніть поля вручну</p></div></div><form className="panel-body hri-form" onSubmit={calculate} noValidate>
      {fields.map(field => <div className="hri-field" key={field.key}><label htmlFor={'hri-' + field.key}>{field.label}</label><input id={'hri-' + field.key} aria-invalid={invalidFields.includes(field.key) || undefined} aria-describedby={'hri-help-' + field.key} type="number" step="any" min={field.min} max={field.max} required value={values[field.key]} onChange={e => { resetResult(); setOrigin('Ручне введення'); setValues(v => ({ ...v, [field.key]: e.target.value })) }} /><small id={'hri-help-' + field.key}>{invalidFields.includes(field.key) && 'Введіть число в допустимому діапазоні. '}Індекс враховує {field.model[0]}…{field.model[1]}; значення за цими межами рахуються як найближча межа.</small></div>)}
      <p className="data-caption">Джерело параметрів: {origin}</p><button disabled={loading}>{loading ? 'Обчислення…' : 'Розрахувати HRI'}</button>
      {loading && <p role="status">Рахуємо HRI…</p>}{error && <p role="alert" className="inline-error">{error}</p>}
    </form></section>
    <section className="panel result-panel" aria-label="Результат HRI"><div className="panel-heading"><h2>Результат аналізу</h2></div><div className="panel-body">{result ? <><HriScale value={result.hri} label="Числовий індекс HRI" /><dl className="effective-inputs"><dt>Температура для розрахунку</dt><dd>{result.effective_inputs.avg_temp} °C</dd><dt>Радіація для розрахунку</dt><dd>{result.effective_inputs.solar} W/m²</dd><dt>Вологість для розрахунку</dt><dd>{result.effective_inputs.humidity} %</dd></dl></> : <p className="empty-hint">Результат з’явиться після успішного розрахунку. До цього значення індексу не підставляється.</p>}</div></section></div>
    {result && <section className="panel"><div className="panel-body"><HealthAdvice values={result.inputs} hri={result.hri} basis="За значеннями, з якими рахували HRI." /></div></section>}
    <AriBlock />
  </>
}
