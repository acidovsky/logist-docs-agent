import { describe, expect, it } from 'vitest'
import { COUNTERPARTY_ROLES, formatShortName } from './types'

describe('formatShortName', () => {
  it('сокращает ФИО до фамилии с инициалами', () => {
    expect(formatShortName('Герц Станислав Сергеевич')).toBe('Герц С.С.')
    expect(formatShortName('Осядовский Александр')).toBe('Осядовский А.')
  })

  it('оставляет уже сокращённое имя как есть', () => {
    expect(formatShortName('Герц С. С.')).toBe('Герц С. С.')
  })

  it('сохраняет маркер ИП и сокращает ФИО после него', () => {
    expect(formatShortName('Индивидуальный предприниматель Баранова Анна Андреевна')).toBe(
      'ИП Баранова А.А.',
    )
  })

  it('убирает правовую форму у организаций', () => {
    expect(formatShortName('Общество с ограниченной ответственностью «ГОЛД ЛАЙН»')).toBe(
      'ГОЛД ЛАЙН',
    )
    expect(formatShortName('ООО Ромашка')).toBe('Ромашка')
  })

  it('email и одиночную фамилию возвращает как есть', () => {
    expect(formatShortName('gss@tkdon.ru')).toBe('gss@tkdon.ru')
    expect(formatShortName('Иванов')).toBe('Иванов')
  })

  it('пустую строку не превращает в текст', () => {
    expect(formatShortName('')).toBe('')
    expect(formatShortName('   ')).toBe('')
  })
})

describe('COUNTERPARTY_ROLES', () => {
  it('содержит стандартные роли участников Saby без дублей', () => {
    for (const role of [
      'Грузоотправитель',
      'Грузополучатель',
      'Перевозчик',
      'Экспедитор',
      'Субэкспедитор',
      'Заказчик',
      'Лицо, осуществляющее погрузку',
      'Продавец',
      'Покупатель',
      'Арендодатель',
      'Арендатор',
    ]) {
      expect(COUNTERPARTY_ROLES).toContain(role)
    }
    expect(new Set(COUNTERPARTY_ROLES).size).toBe(COUNTERPARTY_ROLES.length)
  })
})
