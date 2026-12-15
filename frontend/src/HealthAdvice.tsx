import { hriLevel } from './HriScale'
import type { ClimateInputs } from './monitoring-api'

// +7 and below zero come from the MOZ pages (hypothermia is possible at +7; sub-zero air is dangerous).
export const COLD_C = 7
const FROST_C = 0
// Project choices, the sources give no number: a hot day or hour, strong sun, and humidity that worsens cold or heat.
const HEAT_C = 25
const SUN_WM2 = 250
const DAMP_COLD_PERCENT = 80
const DAMP_HEAT_PERCENT = 70

const MOZ_COLD = 'https://moz.gov.ua/uk/jak-uniknuti-pereoholodzhennja-ta-obmorozhennja-pravila-bezpeki'
const MOZ_PREVENTION = 'https://moz.gov.ua/uk/profilaktika-pereoholodzhennja-jak-zberegti-zdorov%E2%80%99ja-v-holod'
const MOZ_STROKE = 'https://moz.gov.ua/uk/teplovij-udar-yak-uniknuti-peregrivu-pid-chas-silnoyi-speki-2'
const MOZ_COOLING = 'https://moz.gov.ua/uk/jak-pravilno-oholodzhuvatisja-u-speku'
const WHO_HEAT = 'https://www.who.int/news-room/fact-sheets/detail/climate-change-heat-and-health'
const WHO_UV = 'https://www.who.int/news-room/fact-sheets/detail/ultraviolet-radiation'
const titles: Record<string, string> = {
  [MOZ_COLD]: 'МОЗ: переохолодження та обмороження', [MOZ_PREVENTION]: 'МОЗ: здоров’я в холод',
  [MOZ_STROKE]: 'МОЗ: тепловий удар', [MOZ_COOLING]: 'МОЗ: охолодження у спеку',
  [WHO_HEAT]: 'ВООЗ: спека і здоров’я', [WHO_UV]: 'ВООЗ: ультрафіолет',
}

export function adviceFor({ avg_temp, humidity, solar }: ClimateInputs, hri: number) {
  const tips: { text: string; source: string }[] = []
  const add = (source: string, text: string) => tips.push({ text, source })
  const cold = avg_temp <= COLD_C
  if (cold) {
    add(MOZ_COLD, 'Одягайтеся тепло й багатошарово, але так, щоб не спітніти: на морозі це небезпечно.')
    add(MOZ_COLD, 'Відмовтеся від алкоголю та куріння: спиртне прискорює втрату тепла.')
    add(MOZ_COLD, 'Тремтіння, оніміння, млявість, сонливість чи нечітка вимова — ознаки переохолодження: зайдіть у тепло, випийте теплий напій і поїжте.')
    add(MOZ_PREVENTION, 'Переохолодження можливе навіть за +7 °C. У групі ризику вагітні, діти, люди з інвалідністю та хронічними хворобами.')
    if (humidity >= DAMP_COLD_PERCENT) add(MOZ_PREVENTION, 'Вітер і висока вологість посилюють охолодження: уникайте тісного та вологого взуття.')
  }
  if (avg_temp < FROST_C) add(MOZ_COLD, 'Білі чи сіро-жовті, тверді або онімілі ділянки шкіри — ознаки обмороження. Не розтирайте їх снігом, не опускайте в гарячу воду й не прикладайте до батареї.')
  if (avg_temp >= HEAT_C) {
    add(WHO_HEAT, 'Пийте воду регулярно: склянку щогодини, щонайменше 2–3 літри на день.')
    add(WHO_HEAT, 'Уникайте важких навантажень у найспекотніші години та за можливості проводьте 2–3 години на день у прохолоді.')
    add(MOZ_COOLING, 'Відмовтеся від алкоголю, солодких і кофеїновмісних напоїв; не пийте надто холодне.')
    add(MOZ_STROKE, 'Не залишайте дітей і тварин у зачинених авто.')
    add(MOZ_STROKE, 'Сплутаність свідомості, нудота, сильний головний біль, прискорене серцебиття — ознаки теплового удару: перенесіть людину в тінь і телефонуйте 103.')
    if (humidity >= DAMP_HEAT_PERCENT) add(WHO_HEAT, 'Висока вологість посилює теплове навантаження.')
  }
  // Not in the cold: a bright frosty day must not read as a sunbathing warning.
  if (solar >= SUN_WM2 && !cold) {
    add(WHO_UV, 'Обмежте перебування на полуденному сонці, шукайте тінь.')
    add(WHO_UV, 'Носіть закритий одяг, капелюх із широкими крисами та сонцезахисні окуляри; на відкриту шкіру наносьте сонцезахисний крем.')
  }
  const level = hriLevel(hri)
  const hriLine = cold
    ? 'Індекс HRI не враховує холод, тому навіть низький рівень не означає, що ризику немає: орієнтуйтеся на поради про холод.'
    : level === 'низький' ? 'HRI низький: за спекою, сонцем і вологістю індекс не бачить підвищеного ризику.'
      : level === 'помірний' ? 'HRI помірний: стежте за самопочуттям, пийте воду й не перегрівайтеся.'
        : 'HRI високий: уникайте навантажень на спеці, тримайтеся прохолоди й пийте воду.'
  // A raised level gives advice of its own in hriLine, so it needs its source even with no tips.
  const hriAdvises = !cold && level !== 'низький'
  const sources = [...new Set([...tips.map(tip => tip.source), ...(hriAdvises ? [WHO_HEAT] : [])])]
  return { tips, hriLine, hriAdvises, sources }
}

export function HealthAdvice({ values, hri, basis }: { values: ClimateInputs; hri: number; basis: string }) {
  const { tips, hriLine, hriAdvises, sources } = adviceFor(values, hri)
  return <section className="health-advice" aria-label="Поради для здоров’я">
    <h3>Поради для здоров’я</h3>
    <p className="data-caption">{basis} Загальні поради, не медичний діагноз.</p>
    {tips.length ? <ul>{tips.map(tip => <li key={tip.text}>{tip.text}</li>)}</ul> : !hriAdvises && <p>Особливих погодних застережень за цими значеннями немає.</p>}
    <p>{hriLine}</p>
    {sources.length > 0 && <p className="data-caption">Джерела: {sources.map((url, index) => <span key={url}>{index > 0 && ' · '}<a href={url} target="_blank" rel="noreferrer">{titles[url]}</a></span>)}</p>}
  </section>
}
