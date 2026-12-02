import { MultiSelect } from './MultiSelect'
import {
  createDefaultDealFilters,
  hasActiveDealFilters,
  type DealTableFilters,
} from './dealFilters'

interface DealFiltersBarProps {
  filters: DealTableFilters
  onFiltersChange: (next: DealTableFilters) => void
}

const STATUS_OPTIONS: [string, string][] = [
  ['open', 'Открыта'],
  ['complete', 'Комплектная'],
]

// Переключатель «мои» / «открытые» в стиле фильтров смарт-таблицы.
function ToggleFilter({
  label,
  checked,
  onChange,
}: {
  label: string
  checked: boolean
  onChange: (value: boolean) => void
}) {
  return (
    <div className="st-filter-field">
      <span className="st-filter-label">{label}</span>
      <label className="st-toggle">
        <input
          type="checkbox"
          className="sr-only"
          checked={checked}
          onChange={(event) => onChange(event.target.checked)}
        />
        <span aria-hidden="true" className="st-toggle__track">
          <span className="st-toggle__thumb" />
        </span>
        <span className="st-toggle__text">{checked ? 'Да' : 'Нет'}</span>
      </label>
    </div>
  )
}

// Панель фильтров смарт-таблицы сделок.
export function DealFiltersBar({ filters, onFiltersChange }: DealFiltersBarProps) {
  const active = hasActiveDealFilters(filters)

  return (
    <div className="st-filters-bar">
      <div className="st-filters-row">
        <MultiSelect
          label="Статус"
          hint="Снимите галочку, чтобы скрыть статус"
          options={STATUS_OPTIONS}
          hidden={filters.hiddenStatuses}
          onChange={(next) => onFiltersChange({ ...filters, hiddenStatuses: next })}
        />

        <ToggleFilter
          label="Мои сделки"
          checked={filters.mineOnly}
          onChange={(value) => onFiltersChange({ ...filters, mineOnly: value })}
        />

        <ToggleFilter
          label="Открытые"
          checked={filters.openOnly}
          onChange={(value) => onFiltersChange({ ...filters, openOnly: value })}
        />

        <div className="st-filter-field st-filter-field--reset">
          <span className="st-filter-label">&nbsp;</span>
          <button
            type="button"
            className="st-button"
            onClick={() => onFiltersChange(createDefaultDealFilters())}
            disabled={!active}
          >
            Очистить
          </button>
        </div>
      </div>
    </div>
  )
}
