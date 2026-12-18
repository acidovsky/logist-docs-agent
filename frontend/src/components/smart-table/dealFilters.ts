import {
  getDealStatusLabel,
  SECTION_TABS,
  type Deal,
} from '../../api/types'

// Состояние фильтров смарт-таблицы сделок.
export interface DealTableFilters {
  query: string
  mineOnly: boolean
  openOnly: boolean
  hiddenStatuses: Set<string>
}

// Фильтры по умолчанию: свои открытые сделки, как было на странице.
export function createDefaultDealFilters(): DealTableFilters {
  return {
    query: '',
    mineOnly: true,
    openOnly: true,
    hiddenStatuses: new Set(),
  }
}

// Применение поиска и фильтров к списку сделок.
export function applyDealFilters(
  deals: Deal[],
  filters: DealTableFilters,
): Deal[] {
  const query = filters.query.trim().toLowerCase()

  return deals.filter((deal) => {
    if (filters.mineOnly && !deal.is_owner && !deal.is_assigned) return false
    if (filters.openOnly && deal.status !== 'open') return false
    if (filters.hiddenStatuses.has(String(deal.status_id ?? deal.status))) {
      return false
    }

    if (query) {
      const haystack = [
        String(deal.id),
        deal.number != null ? `#${deal.number}` : '',
        deal.title,
        deal.owner_email,
        deal.assigned_to_email,
        deal.status_name || getDealStatusLabel(deal.status),
        ...SECTION_TABS.map((tab) => tab.label),
      ]
        .join(' ')
        .toLowerCase()
      if (!haystack.includes(query)) return false
    }

    return true
  })
}

// Фильтры в формате JSON для профиля пользователя.
export interface SavedDealFilters {
  query: string
  mineOnly: boolean
  openOnly: boolean
  hiddenStatuses: string[]
}

// Преобразовать фильтры в сохраняемый вид.
export function serializeDealFilters(filters: DealTableFilters): SavedDealFilters {
  return {
    query: filters.query,
    mineOnly: filters.mineOnly,
    openOnly: filters.openOnly,
    hiddenStatuses: [...filters.hiddenStatuses],
  }
}

// Восстановить фильтры из профиля; неизвестные поля заменяются значениями
// по умолчанию, чтобы старые настройки не ломали страницу.
export function parseDealFilters(raw: unknown): DealTableFilters {
  const defaults = createDefaultDealFilters()
  if (!raw || typeof raw !== 'object') return defaults
  const data = raw as Partial<SavedDealFilters>
  const hiddenStatuses = Array.isArray(data.hiddenStatuses)
    ? data.hiddenStatuses.filter((value): value is string => typeof value === 'string')
    : []
  return {
    query: typeof data.query === 'string' ? data.query : defaults.query,
    mineOnly: typeof data.mineOnly === 'boolean' ? data.mineOnly : defaults.mineOnly,
    openOnly: typeof data.openOnly === 'boolean' ? data.openOnly : defaults.openOnly,
    hiddenStatuses: new Set(hiddenStatuses),
  }
}

// Есть ли хотя бы один активный фильтр.
export function hasActiveDealFilters(filters: DealTableFilters): boolean {
  return (
    filters.query.trim() !== '' ||
    !filters.mineOnly ||
    !filters.openOnly ||
    filters.hiddenStatuses.size > 0
  )
}
