import { useMemo } from 'react'
import type { SabyDocumentItem } from '../../api/types'
import { MultiSelect } from './MultiSelect'
import {
  createEmptySabyFilters,
  hasActiveSabyFilters,
  type SabyTableFilters,
} from './tableFilters'

interface TableFiltersBarProps {
  documents: SabyDocumentItem[]
  filters: SabyTableFilters
  onFiltersChange: (next: SabyTableFilters) => void
}

// Панель фильтров смарт-таблицы документов Saby.
export function TableFiltersBar({ documents, filters, onFiltersChange }: TableFiltersBarProps) {
  const uniqueTypes = useMemo(() => {
    const map = new Map<string, string>()
    documents.forEach((doc) => {
      if (doc.type) map.set(doc.type, doc.type_name || doc.type)
    })
    return [...map.entries()].sort((a, b) =>
      a[1].localeCompare(b[1], 'ru', { sensitivity: 'base' }),
    )
  }, [documents])

  const uniqueStates = useMemo(() => {
    const set = new Set<string>()
    documents.forEach((doc) => {
      const state = doc.state.trim()
      if (state) set.add(state)
    })
    return [...set]
      .sort((a, b) => a.localeCompare(b, 'ru', { sensitivity: 'base' }))
      .map((state) => [state, state] as [string, string])
  }, [documents])

  const active = hasActiveSabyFilters(filters)

  return (
    <div className="st-filters-bar">
      <div className="st-filters-row">
        <label className="st-filter-field st-filter-field--search">
          <span className="st-filter-label">Поиск</span>
          <input
            type="search"
            className="st-input"
            placeholder="Номер, название, контрагент…"
            value={filters.query}
            onChange={(event) => onFiltersChange({ ...filters, query: event.target.value })}
          />
        </label>

        <label className="st-filter-field">
          <span className="st-filter-label">Дата с</span>
          <input
            type="date"
            className="st-input"
            value={filters.dateFrom}
            onChange={(event) =>
              onFiltersChange({ ...filters, dateFrom: event.target.value })
            }
          />
        </label>

        <label className="st-filter-field">
          <span className="st-filter-label">Дата по</span>
          <input
            type="date"
            className="st-input"
            value={filters.dateTo}
            onChange={(event) =>
              onFiltersChange({ ...filters, dateTo: event.target.value })
            }
          />
        </label>

        <MultiSelect
          label="Тип документа"
          hint="Снимите галочку, чтобы скрыть тип"
          options={uniqueTypes}
          hidden={filters.hiddenTypes}
          onChange={(next) => onFiltersChange({ ...filters, hiddenTypes: next })}
        />

        <MultiSelect
          label="Состояние"
          hint="Снимите галочку, чтобы скрыть состояние"
          options={uniqueStates}
          hidden={filters.hiddenStates}
          onChange={(next) => onFiltersChange({ ...filters, hiddenStates: next })}
        />

        <div className="st-filter-field st-filter-field--reset">
          <span className="st-filter-label">&nbsp;</span>
          <button
            type="button"
            className="st-button"
            onClick={() => onFiltersChange(createEmptySabyFilters())}
            disabled={!active}
          >
            Очистить
          </button>
        </div>
      </div>
    </div>
  )
}
