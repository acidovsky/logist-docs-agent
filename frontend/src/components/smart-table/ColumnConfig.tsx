import { useEffect, useRef, useState } from 'react'
import type { Column } from '@tanstack/react-table'
import { SECTION_TABS } from '../../api/types'

interface ColumnConfigProps<T> {
  columns: Column<T, unknown>[]
}

// Название колонки для меню настроек: заголовок может быть строкой или функцией.
function columnLabel<T>(column: Column<T, unknown>): string {
  const header = column.columnDef.header
  if (typeof header === 'string') return header
  if (column.id.startsWith('section_')) {
    const key = column.id.slice('section_'.length)
    return SECTION_TABS.find((tab) => tab.key === key)?.label ?? column.id
  }
  if (column.id === 'transport_documents') return 'Транспортные документы'
  return column.id
}

// Выпадающий список с галочками — какие колонки показывать.
export function ColumnConfig<T>({ columns }: ColumnConfigProps<T>) {
  const [isOpen, setIsOpen] = useState(false)
  const rootRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!isOpen) return
    function handlePointerDown(event: MouseEvent) {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) {
        setIsOpen(false)
      }
    }
    document.addEventListener('mousedown', handlePointerDown)
    return () => document.removeEventListener('mousedown', handlePointerDown)
  }, [isOpen])

  const hideable = columns.filter((column) => column.getCanHide())

  return (
    <div className="st-column-config" ref={rootRef}>
      <button
        type="button"
        className="st-button"
        onClick={() => setIsOpen((value) => !value)}
        aria-expanded={isOpen}
        aria-haspopup="true"
      >
        Настроить колонки
      </button>
      {isOpen && (
        <div className="st-column-config-dropdown">
          {hideable.map((column) => (
            <label key={column.id} className="st-column-config-item">
              <input
                type="checkbox"
                checked={column.getIsVisible()}
                onChange={column.getToggleVisibilityHandler()}
              />
              <span title={columnLabel(column)}>{columnLabel(column)}</span>
            </label>
          ))}
        </div>
      )}
    </div>
  )
}
