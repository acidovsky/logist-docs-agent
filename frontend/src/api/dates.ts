// Даты в полях заказа хранятся как ДД.ММ.ГГГГ, а нативный date-пикер
// работает с ГГГГ-ММ-ДД. Преобразования живут отдельно, чтобы шапка
// карточки и панель полей не расходились в формате.

const DATE_PICKER_FIELDS = ['дата_погрузки', 'дата_выгрузки']

export function isDatePickerField(fieldKey: string): boolean {
  return DATE_PICKER_FIELDS.includes(fieldKey.toLowerCase())
}

export function toDateInputValue(value: string | null | undefined): string {
  const text = (value ?? '').trim()
  const ru = /^(\d{2})\.(\d{2})\.(\d{4})$/.exec(text)
  if (ru) return `${ru[3]}-${ru[2]}-${ru[1]}`
  if (/^\d{4}-\d{2}-\d{2}$/.test(text)) return text
  return ''
}

export function fromDateInputValue(value: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value)
  return match ? `${match[3]}.${match[2]}.${match[1]}` : ''
}
