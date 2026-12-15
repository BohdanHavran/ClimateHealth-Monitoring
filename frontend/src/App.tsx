import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { ErrorBoundary } from './ErrorBoundary'
import { HistoryPanel } from './HistoryPanel'
import { HriPage } from './HriPage'
import { WeatherPanel } from './WeatherPanel'
import './styles.css'
import './monitoring.css'

const MapPage = lazy(() => import('./MapPage').then(module => ({ default: module.MapPage })))
const ForecastPage = lazy(() => import('./ForecastPage').then(module => ({ default: module.ForecastPage })))
const pages = ['dashboard', 'hri', 'forecast', 'map', 'history'] as const
type Page = typeof pages[number]
function readPage(): Page { const page = window.location.hash.slice(1); return pages.includes(page as Page) ? page as Page : 'dashboard' }

export default function App() {
  const [page, setPage] = useState<Page>(readPage)
  const main = useRef<HTMLElement>(null)
  useEffect(() => { const update = () => { setPage(readPage()); main.current?.focus(); window.scrollTo?.(0, 0) }; window.addEventListener('hashchange', update); return () => window.removeEventListener('hashchange', update) }, [])
  useEffect(() => { document.title = `${links.find(link => link.id === page)?.label} — ClimateHealth` })
  const links = [{ id: 'dashboard', label: 'Головна панель' }, { id: 'hri', label: 'Розрахунок HRI' }, { id: 'forecast', label: 'Прогноз погоди' }, { id: 'map', label: 'Інтерактивна карта' }, { id: 'history', label: 'Архів досліджень' }]
  return <div className="app-shell"><a className="skip-link" href="#main-content" onClick={event => { event.preventDefault(); main.current?.focus() }}>Перейти до вмісту</a><header className="topbar"><a className="brand" href="#dashboard" aria-label="ClimateHealth — головна"><span className="brand-icon" aria-hidden="true">C</span>ClimateHealth</a><span className="workspace">ДОСЛІДНИЦЬКИЙ ПРОСТІР</span></header>
    <div className="workspace-layout"><aside><div className="sidebar-content"><nav aria-label="Головна навігація"><p className="nav-label">МОНІТОРИНГ</p>{links.map(link => <a key={link.id} className={page === link.id ? 'nav-current' : 'nav-link'} href={'#' + link.id} aria-current={page === link.id ? 'page' : undefined}>{link.label}</a>)}</nav><div className="sidebar-note">Кліматичні умови<br/><strong>Дані перед висновками.</strong><p>Джерело, час і якість — передумови обґрунтованого аналізу.</p><span>Ризик за кліматичними умовами на завтра й 7 днів та поради для здоров’я. Не медичний діагноз.</span></div></div></aside>
    <main id="main-content" ref={main} tabIndex={-1}>
      {page === 'dashboard' && <><div className="page-heading"><div><p className="eyebrow">CLIMATEHEALTH / ОГЛЯД</p><h1>Клімат у фокусі</h1><p className="subtitle">Погода зараз, ризик за кліматичними умовами на завтра й 7 днів і поради для здоров’я.</p></div><a className="secondary page-link" href="#hri">Перейти до HRI →</a></div><WeatherPanel /><div className="quick-links"><a href="#map"><strong>Дослідити на карті <span aria-hidden="true">↗</span></strong><span>Населені пункти, погода та HRI</span></a><a href="#hri"><strong>Аналіз кліматичних умов <span aria-hidden="true">↗</span></strong><span>Індекс погодного ризику HRI для вашого міста</span></a><a href="#forecast"><strong>Прогноз на завтра <span aria-hidden="true">↗</span></strong><span>Ризик на завтра й 7 днів, поради для здоров’я</span></a><a href="#history"><strong>Архів досліджень <span aria-hidden="true">↗</span></strong><span>Щомісячні показники без прив’язки до міста</span></a></div></>}
      {page === 'hri' && <HriPage />}
      {page === 'forecast' && <ErrorBoundary><Suspense fallback={<p role="status">Завантаження прогнозу…</p>}><ForecastPage /></Suspense></ErrorBoundary>}
      {page === 'map' &&<ErrorBoundary><Suspense fallback={<p role="status">Завантаження карти…</p>}><MapPage /></Suspense></ErrorBoundary>}
      {page === 'history' && <><h1 className="sr-only">Архів досліджень</h1><HistoryPanel /></>}
      <footer>ClimateHealth · Дослідницька система: погодний ризик і поради для здоров’я. HRI — не медичний діагноз і не ймовірність захворювання.</footer>
    </main></div></div>
}
