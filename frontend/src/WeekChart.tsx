import { useEffect, useRef } from 'react'
import * as echarts from 'echarts/core'
import { LineChart } from 'echarts/charts'
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import type { WeekForecast } from './monitoring-api'

echarts.use([LineChart, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer])
export function WeekChart({ week }: { week: WeekForecast }) {
  const element = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!element.current) return
    const chart = echarts.init(element.current)
    const style = getComputedStyle(element.current)
    const ink = style.getPropertyValue('--color-muted').trim() || '#52675f'
    const primary = style.getPropertyValue('--color-primary').trim() || '#1c6254'
    // Continuous days: today has neither an observation nor a forecast, so the gap stays visible.
    const today = new Date(week.days[0].target_date)
    today.setUTCDate(today.getUTCDate() - 1)
    const dates = [...week.history.map(r => r.date), today.toISOString().slice(0, 10), ...week.days.map(r => r.target_date)]
    const past = week.history.map(r => Number(r.avg_temp.toFixed(1)))
    const ahead = [...past.map(() => null), null, ...week.days.map(r => Number(r.values.avg_temp.toFixed(1)))]
    chart.setOption({
      animation: false,
      textStyle: { fontFamily: 'system-ui, sans-serif', color: ink, fontSize: 15 },
      color: [ink, primary], grid: { left: 48, right: 24, top: 56, bottom: 36 },
      legend: { top: 0, textStyle: { color: ink, fontSize: 15 } },
      tooltip: { trigger: 'axis', renderMode: 'richText' },
      xAxis: { type: 'category', data: dates.map(d => d.slice(8) + '.' + d.slice(5, 7)), axisLabel: { hideOverlap: true, color: ink, fontSize: 15 }, axisLine: { lineStyle: { color: ink } } },
      yAxis: { type: 'value', name: '°C', axisLabel: { color: ink, fontSize: 15 }, splitLine: { lineStyle: { color: '#e5ece7', type: 'dashed' } } },
      series: [
        { name: 'Минулий тиждень', type: 'line', data: past, symbolSize: 7, lineStyle: { width: 3 } },
        { name: 'Прогноз на 7 днів', type: 'line', data: ahead, symbolSize: 9, lineStyle: { width: 3, type: 'dashed' } },
      ],
    })
    const observer = new ResizeObserver(() => chart.resize())
    observer.observe(element.current)
    return () => { observer.disconnect(); chart.dispose() }
  }, [week])
  return <div ref={element} className="chart" role="img" aria-label="Графік середньої температури за минулий тиждень і прогноз на 7 днів; точні значення наведено в таблиці" />
}
