import { useEffect, useRef } from 'react'
import * as echarts from 'echarts/core'
import { LineChart } from 'echarts/charts'
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import type { Ari } from './monitoring-api'

echarts.use([LineChart, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer])
const WEEK = 7 * 24 * 60 * 60 * 1000
const day = (ms: number) => new Date(ms).toISOString().slice(0, 10)

// One slot per calendar week: an unpublished week stays empty, so neither line is drawn through it.
export function weeklySeries({ weeks, forecast, forecast_with_weather: withWeather }: Ari) {
  const first = Date.parse(weeks[0].week_start)
  const last = Math.max(...[weeks[weeks.length - 1], forecast, withWeather].map(w => w ? Date.parse(w.week_start) : first))
  const starts = Array.from({ length: Math.round((last - first) / WEEK) + 1 }, (_, i) => day(first + i * WEEK))
  const at = (rate: number | null | undefined) => rate == null ? null : Number(rate.toFixed(1))
  const point = (week: typeof forecast | undefined) => starts.map(s => at(week?.week_start === s ? week.rate_per_100k : null))
  const published = starts.map(s => weeks.find(w => w.week_start === s))
  return {
    starts,
    actual: published.map(w => at(w?.rate_per_100k)),
    forecast: point(forecast),
    withWeather: point(withWeather),
    temperature: published.map(w => at(w?.temp_mean_c)),
  }
}

export function AriChart({ ari }: { ari: Ari }) {
  const element = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!element.current) return
    const chart = echarts.init(element.current)
    const style = getComputedStyle(element.current)
    const ink = style.getPropertyValue('--color-muted').trim() || '#52675f'
    const primary = style.getPropertyValue('--color-primary').trim() || '#1c6254'
    const series = weeklySeries(ari)
    const weather = series.temperature.some(t => t !== null)
    const warm = style.getPropertyValue('--color-focus').trim() || '#155c96'
    // Four legend entries need more room above the plot on a phone.
    const narrow = element.current.clientWidth < 600
    const axis = { type: 'value', scale: true, axisLabel: { color: ink, fontSize: 15 } }
    chart.setOption({
      animation: false,
      textStyle: { fontFamily: 'system-ui, sans-serif', color: ink, fontSize: 15 },
      grid: { left: 56, right: weather ? 48 : 24, top: narrow ? 136 : 88, bottom: 36 },
      legend: { top: 0, textStyle: { color: ink, fontSize: 15 } },
      tooltip: { trigger: 'axis', renderMode: 'richText' },
      xAxis: { type: 'category', data: series.starts.map(d => d.slice(8) + '.' + d.slice(5, 7)), axisLabel: { hideOverlap: true, color: ink, fontSize: 15 }, axisLine: { lineStyle: { color: ink } } },
      yAxis: [{ ...axis, name: 'на 100 000', splitLine: { lineStyle: { color: '#e5ece7', type: 'dashed' } } }, { ...axis, name: weather ? '°C' : '', show: weather, splitLine: { show: false } }],
      // showAllSymbol: a lone point would otherwise vanish with its hidden axis label on narrow screens.
      series: [
        { name: 'Випадки', type: 'line', data: series.actual, color: ink, symbolSize: 7, lineStyle: { width: 3 } },
        { name: 'Прогноз без погоди', type: 'line', data: series.forecast, color: primary, symbol: 'diamond', symbolSize: 16, showAllSymbol: true },
        ...(ari.forecast_with_weather ? [{ name: 'Прогноз з погодою', type: 'line', data: series.withWeather, color: primary, symbol: 'emptyTriangle', symbolSize: 16, showAllSymbol: true }] : []),
        ...(weather ? [{ name: 'Температура, °C', type: 'line', yAxisIndex: 1, data: series.temperature, color: warm, symbol: 'none', lineStyle: { width: 2, type: 'dashed' } }] : []),
      ],
    })
    const observer = new ResizeObserver(() => chart.resize())
    observer.observe(element.current)
    return () => { observer.disconnect(); chart.dispose() }
  }, [ari])
  return <div ref={element} className="chart ari-chart" role="img" aria-label="Графік тижневої захворюваності на ГРВІ, середньої температури та прогнозів; значення наведено в тексті й таблиці нижче" />
}
