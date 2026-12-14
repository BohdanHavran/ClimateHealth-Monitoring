// Межі рівнів ті самі, що в бекенді: climat.py get_hri_impact (≤0.30, ≤0.70).
export const hriLevel = (value: number) => value <= 0.3 ? 'низький' : value <= 0.7 ? 'помірний' : 'високий'
export const HRI_HINT = 'HRI — індекс погодного ризику від 0 до 1. Він зростає, коли стає спекотніше, сонячніше й вологіше; холод індекс не враховує. До 0,30 — низький рівень, до 0,70 — помірний, вище — високий.'

export function HriScale({ value, label }: { value: number; label: string }) {
  return <>
    <output className="hri-number" aria-label={label}>{value.toFixed(2)}</output>
    <p className="hri-level">Рівень: <strong>{hriLevel(value)}</strong></p>
    <meter min="0" max="1" value={value} aria-label={`Шкала: ${label}`} />
    <div className="meter-labels"><span>0 · низький</span><span>1 · високий</span></div>
    <p className="data-caption">{HRI_HINT}</p>
  </>
}
