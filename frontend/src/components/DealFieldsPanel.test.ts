import { describe, expect, it } from 'vitest'
import { autoCorrectDate, isValidDateValue } from './DealFieldsPanel'

describe('isValidDateValue', () => {
  it('принимает голые даты в обоих форматах', () => {
    expect(isValidDateValue('01.12.2026')).toBe(true)
    expect(isValidDateValue('2026-12-01')).toBe(true)
  })

  it('принимает дату и время событий', () => {
    expect(isValidDateValue('01.12.2026 10:00')).toBe(true)
    expect(isValidDateValue('01.12.2026 10:00:45')).toBe(true)
    expect(isValidDateValue('2026-12-01 10:00')).toBe(true)
    expect(isValidDateValue('2026-12-01T10:00:45')).toBe(true)
  })

  it('отклоняет несуществующие даты и время', () => {
    expect(isValidDateValue('31.02.2026')).toBe(false)
    expect(isValidDateValue('01.12.2026 25:00')).toBe(false)
    expect(isValidDateValue('01.12.2026 10:60')).toBe(false)
    expect(isValidDateValue('01/12/2026')).toBe(false)
  })
})

describe('autoCorrectDate', () => {
  it('исправляет разделители и дополняет короткие части', () => {
    expect(autoCorrectDate('1/2/26')).toBe('01.02.2026')
    expect(autoCorrectDate('2026-12-01')).toBe('01.12.2026')
  })

  it('сохраняет время события при исправлении даты', () => {
    // Без секунд время дополняется до канонического для Saby вида
    // «ДД.ММ.ГГГГ ЧЧ:ММ:СС».
    expect(autoCorrectDate('01/12/2026 9:05')).toBe('01.12.2026 09:05:00')
    expect(autoCorrectDate('2026-12-01T10:00:45')).toBe('01.12.2026 10:00:45')
    expect(autoCorrectDate('01.12.2026 10:00')).toBe('01.12.2026 10:00:00')
  })

  it('не собирает дату из невозможных значений', () => {
    expect(autoCorrectDate('31.02.2026 10:00')).toBeNull()
    expect(autoCorrectDate('01.12.2026 25:00')).toBeNull()
  })
})
