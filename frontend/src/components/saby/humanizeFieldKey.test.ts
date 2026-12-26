import { describe, expect, it } from 'vitest'
import { humanizeFieldKey } from './humanizeFieldKey'

describe('humanizeFieldKey', () => {
  it('разбивает слитные ключи Saby на слова', () => {
    expect(humanizeFieldKey('СсылкаНаPDF')).toBe('Ссылка на PDF')
    expect(humanizeFieldKey('СсылкаВКабинет')).toBe('Ссылка в кабинет')
    expect(humanizeFieldKey('УдаленКонтрагентом')).toBe('Удален контрагентом')
    expect(humanizeFieldKey('СсылкаНаHTML')).toBe('Ссылка на HTML')
    expect(humanizeFieldKey('ДатаВремяСоздания')).toBe('Дата время создания')
  })

  it('оставляет аббревиатуры заглавными', () => {
    expect(humanizeFieldKey('СуммаБезНДС')).toBe('Сумма без НДС')
    expect(humanizeFieldKey('СвЮЛ')).toBe('Св ЮЛ')
    expect(humanizeFieldKey('СсылкаНаPDF')).toContain('PDF')
  })

  it('не ломает обычные слова и пустые значения', () => {
    expect(humanizeFieldKey('Название')).toBe('Название')
    expect(humanizeFieldKey('АдресЮридический')).toBe('Адрес юридический')
    expect(humanizeFieldKey('')).toBe('')
  })
})
