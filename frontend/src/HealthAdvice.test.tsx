import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { adviceFor, HealthAdvice } from './HealthAdvice'

const at = (avg_temp: number, humidity = 50, solar = 100, hri = 0.1) => adviceFor({ avg_temp, humidity, solar }, hri)
const text = (advice: ReturnType<typeof adviceFor>) => advice.tips.map(tip => tip.text).join(' ')

describe('Health advice thresholds', () => {
  it('advises about frost and damp cold for a December day in Lviv', () => {
    const advice = at(-1.33, 84.24, 28.08, 0.125)
    expect(text(advice)).toMatch(/багатошарово/)
    expect(text(advice)).toMatch(/ознаки обмороження/)
    expect(text(advice)).toMatch(/вологого взуття/)
    expect(text(advice)).not.toMatch(/теплового удару|полуденному сонці/)
    expect(advice.hriLine).toMatch(/не враховує холод/)
  })
  it('starts cold advice at +7 and frost advice below zero', () => {
    expect(text(at(7))).toMatch(/багатошарово/)
    expect(at(7.1).tips).toEqual([])
    expect(text(at(0))).not.toMatch(/ознаки обмороження/)
    expect(text(at(-0.1))).toMatch(/ознаки обмороження/)
  })
  it('advises about heat and strong sun', () => {
    const advice = at(30, 75, 280, 0.8)
    expect(text(advice)).toMatch(/теплового удару/)
    expect(text(advice)).toMatch(/полуденному сонці/)
    expect(text(advice)).toMatch(/вологість посилює/)
    expect(text(advice)).not.toMatch(/багатошарово/)
    expect(advice.hriLine).toMatch(/HRI високий/)
  })
  it('applies the heat, sun and humidity cut-offs', () => {
    expect(at(24.9).tips).toEqual([])
    expect(text(at(25))).toMatch(/теплового удару/)
    expect(at(15, 50, 249).tips).toEqual([])
    expect(text(at(15, 50, 250))).toMatch(/полуденному сонці/)
    expect(text(at(-5, 50, 400))).not.toMatch(/полуденному сонці/)
    expect(text(at(25, 69))).not.toMatch(/вологість посилює/)
    expect(text(at(25, 70))).toMatch(/вологість посилює/)
    expect(text(at(7, 79))).not.toMatch(/вологого взуття/)
    expect(text(at(7, 80))).toMatch(/вологого взуття/)
    expect(at(15, 99).tips).toEqual([])
  })
  it('links the heat source when only the HRI level advises', () => {
    render(<HealthAdvice values={{ avg_temp: 20, humidity: 95, solar: 200 }} hri={0.5} basis="Тест." />)
    expect(screen.queryByText(/Особливих погодних застережень/)).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'ВООЗ: спека і здоров’я' })).toBeInTheDocument()
  })
  it('backs every tip with a source and calls it general advice', () => {
    for (const advice of [at(-20, 90), at(32, 80, 300, 0.9)]) {
      expect(advice.tips.every(tip => /^https:\/\/(moz\.gov\.ua|www\.who\.int)\//.test(tip.source))).toBe(true)
    }
    render(<HealthAdvice values={{ avg_temp: -20, humidity: 50, solar: 0 }} hri={0} basis="Тест." />)
    expect(screen.getByText(/не медичний діагноз/)).toBeInTheDocument()
    expect(screen.getAllByRole('link').every(link => link.getAttribute('href')?.startsWith('https://moz.gov.ua/'))).toBe(true)
  })
})
