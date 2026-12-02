import type { SabyDocumentItem } from '../../api/types'

// Состояние фильтров смарт-таблицы документов Saby.
export interface SabyTableFilters {
  query: string
  dateFrom: string
  dateTo: string
  hiddenTypes: Set<string>
  hiddenStates: Set<string>
}

// Пустое состояние фильтров (новые Set при каждом вызове).
export function createEmptySabyFilters(): SabyTableFilters {
  return {
    query: '',
    dateFrom: '',
    dateTo: '',
    hiddenTypes: new Set(),
    hiddenStates: new Set(),
  }
}

// Разбор даты Saby: ISO, «дд.мм.гггг» или «дд.мм.гггг чч:мм».
export function parseDocumentDate(raw: string): number | null {
  const value = raw.trim()
  if (!value) return null

  const iso = Date.parse(value)
  if (!Number.isNaN(iso)) return iso

  const match = value.match(/^(\d{2})[./](\d{2})[./](\d{4})(?:\s+(\d{2}):(\d{2}))?/)
  if (match) {
    const [, day, month, year, hours = '00', minutes = '00'] = match
    const parsed = new Date(
      Number(year),
      Number(month) - 1,
      Number(day),
      Number(hours),
      Number(minutes),
    ).getTime()
    return Number.isNaN(parsed) ? null : parsed
  }

  return null
}

// Метка начала/конца суток для фильтра по дате.
function dayStart(raw: string): number | null {
  if (!raw) return null
  const [year, month, day] = raw.split('-').map(Number)
  if (!year || !month || !day) return null
  return new Date(year, month - 1, day, 0, 0, 0, 0).getTime()
}

function dayEnd(raw: string): number | null {
  if (!raw) return null
  const [year, month, day] = raw.split('-').map(Number)
  if (!year || !month || !day) return null
  return new Date(year, month - 1, day, 23, 59, 59, 999).getTime()
}

// Применение фильтров к списку документов.
export function applySabyFilters(
  documents: SabyDocumentItem[],
  filters: SabyTableFilters,
): SabyDocumentItem[] {
  const query = filters.query.trim().toLowerCase()
  const from = dayStart(filters.dateFrom)
  const to = dayEnd(filters.dateTo)

  return documents.filter((doc) => {
    if (filters.hiddenTypes.has(doc.type)) return false
    if (filters.hiddenStates.has(doc.state.trim())) return false

    if (from != null || to != null) {
      const timestamp = parseDocumentDate(doc.date)
      if (timestamp == null) return false
      if (from != null && timestamp < from) return false
      if (to != null && timestamp > to) return false
    }

    if (query) {
      const haystack = [
        doc.number,
        doc.name,
        doc.type_name,
        doc.state,
        doc.party_name,
        doc.party_inn,
      ]
        .join(' ')
        .toLowerCase()
      if (!haystack.includes(query)) return false
    }

    return true
  })
}

// Есть ли хотя бы один активный фильтр.
export function hasActiveSabyFilters(filters: SabyTableFilters): boolean {
  return (
    filters.query.trim() !== '' ||
    filters.dateFrom !== '' ||
    filters.dateTo !== '' ||
    filters.hiddenTypes.size > 0 ||
    filters.hiddenStates.size > 0
  )
}
