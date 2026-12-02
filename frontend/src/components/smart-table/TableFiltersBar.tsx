import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { SabyDocumentItem } from '../../api/types'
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

// Закрытие выпадающего списка по клику вне него.
function useClickOutside(
  ref: React.RefObject<HTMLElement | null>,
  open: boolean,
  onClose: () => void,
) {
  useEffect(() => {
    if (!open) return
    const handler = (event: MouseEvent) => {
      if (ref.current && !ref.current.contains(event.target as Node)) onClose()
    }
    document.addEventListener('mousedown', handler)
    return () => document.removeEventListener('mousedown', handler)
  }, [open, onClose, ref])
}

// Мультивыбор с галочками: типы документов и состояния.
function MultiSelect({
  label,
  hint,
  options,
  hidden,
  onChange,
}: {
  label: string
  hint: string
  options: [string, string][]
  hidden: Set<string>
  onChange: (next: Set<string>) => void
}) {
  const [open, setOpen] = useState(false)
  const rootRef = useRef<HTMLDivElement>(null)
  const close = useCallback(() => setOpen(false), [])
  useClickOutside(rootRef, open, close)

  const allVisible = hidden.size === 0
  const allHidden = options.length > 0 && options.every(([key]) => hidden.has(key))

  function toggle(key: string) {
    const next = new Set(hidden)
    if (next.has(key)) next.delete(key)
    else next.add(key)
    onChange(next)
  }

  return (
    <div className="st-filter-field st-filter-field--menu" ref={rootRef}>
      <span className="st-filter-label">{label}</span>
      <button
        type="button"
        className="st-button st-filter-menu-button"
        onClick={() => setOpen((value) => !value)}
      >
        {hidden.size > 0 ? `Скрыто: ${hidden.size}` : 'Все'} ▾
      </button>
      {open && (
        <div className="st-filter-dropdown">
          <p className="st-filter-hint">{hint}</p>
          <ul className="st-filter-list">
            {options.map(([key, text]) => (
              <li key={key}>
                <label className="st-filter-check">
                  <input
                    type="checkbox"
                    checked={!hidden.has(key)}
                    onChange={() => toggle(key)}
                  />
                  <span title={text}>{text}</span>
                </label>
              </li>
            ))}
          </ul>
          {options.length === 0 && <p className="st-filter-empty">Нет значений в данных</p>}
          {options.length > 0 && (
            <div className="st-filter-footer">
              <button
                type="button"
                className="st-button st-button--small"
                onClick={() => onChange(new Set())}
                disabled={allVisible}
              >
                Выбрать все
              </button>
              <button
                type="button"
                className="st-button st-button--small"
                onClick={() => onChange(new Set(options.map(([key]) => key)))}
                disabled={allHidden}
              >
                Снять все
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  )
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
