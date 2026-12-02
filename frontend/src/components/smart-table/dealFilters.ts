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
    if (filters.mineOnly && !deal.is_owner) return false
    if (filters.openOnly && deal.status !== 'open') return false
    if (filters.hiddenStatuses.has(deal.status)) return false

    if (query) {
      const haystack = [
        String(deal.id),
        deal.title,
        deal.owner_email,
        getDealStatusLabel(deal.status),
        ...SECTION_TABS.map((tab) => tab.label),
      ]
        .join(' ')
        .toLowerCase()
      if (!haystack.includes(query)) return false
    }

    return true
  })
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
