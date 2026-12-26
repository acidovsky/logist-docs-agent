import { useMemo, useState } from 'react'
import {
  createColumnHelper,
  flexRender,
  getCoreRowModel,
  getSortedRowModel,
  useReactTable,
  type ColumnDef,
  type SortingState,
  type VisibilityState,
} from '@tanstack/react-table'
import type { SabyDocumentItem } from '../../api/types'
import { ColumnConfig } from './ColumnConfig'
import { TableFiltersBar } from './TableFiltersBar'
import {
  applySabyFilters,
  hasActiveSabyFilters,
  parseDocumentDate,
  type SabyTableFilters,
} from './tableFilters'
import './smart-table.css'

interface SmartDocumentsTableProps {
  documents: SabyDocumentItem[]
  loading?: boolean
  filters: SabyTableFilters
  onFiltersChange: (next: SabyTableFilters) => void
  // Видимость колонок хранится на странице, чтобы сохранять её в профиле.
  columnVisibility: VisibilityState
  onColumnVisibilityChange: (next: VisibilityState) => void
  selectedId: string | null
  onSelect: (id: string | null) => void
  onOpen: (id: string) => void
}

const columnHelper = createColumnHelper<SabyDocumentItem>()

// Сокращаем длинные состояния, чтобы колонка оставалась компактной.
const STATE_LABELS: Record<string, string> = {
  'Выполнение завершено успешно': 'Завершено успешно',
  'Документ редактируется': 'Черновик',
}

// Тона статусов: от «горячего» красного к зелёному завершению.
type StateTone = 'hot' | 'warm' | 'progress' | 'almost' | 'done' | 'neutral'

const STATE_TONES: Record<string, StateTone> = {
  Заявка: 'hot',
  Новый: 'hot',
  Черновик: 'hot',
  'Документ редактируется': 'hot',
  Создан: 'hot',
  'В пути': 'warm',
  Отправлен: 'warm',
  'На согласовании': 'warm',
  'В обработке': 'progress',
  Обрабатывается: 'progress',
  'В работе': 'progress',
  Доставлен: 'almost',
  Подписан: 'almost',
  Принят: 'almost',
  'Выполнение завершено успешно': 'done',
  'Завершено успешно': 'done',
  Выполнен: 'done',
}

function formatState(value: unknown): string {
  const text = String(value ?? '').trim()
  return STATE_LABELS[text] ?? (text || '—')
}

function stateTone(value: unknown): StateTone {
  const text = String(value ?? '').trim()
  return STATE_TONES[text] ?? 'neutral'
}

// Колонки таблицы документов Saby. Часть колонок скрыта по умолчанию —
// их можно включить в меню «Настроить колонки».
function createColumns(
  onOpen: (id: string) => void,
  onSelect: (id: string | null) => void,
): ColumnDef<SabyDocumentItem, unknown>[] {
  return [
    columnHelper.accessor('number', {
      header: '№',
      cell: (info) => (
        <button
          type="button"
          className="st-number-link"
          title={String(info.getValue() ?? '')}
          onClick={(event) => {
            event.stopPropagation()
            onSelect(info.row.original.id)
            onOpen(info.row.original.id)
          }}
          onDoubleClick={(event) => event.stopPropagation()}
        >
          {info.getValue() || '—'}
        </button>
      ),
    }),
    columnHelper.accessor('name', {
      header: 'Название',
      cell: (info) => (
        <span className="st-name-cell" title={String(info.getValue() ?? '')}>
          {info.getValue() || '—'}
        </span>
      ),
    }),
    columnHelper.accessor('type_name', {
      header: 'Тип',
      cell: (info) => info.getValue() || '—',
    }),
    columnHelper.accessor((row) => parseDocumentDate(row.date) ?? 0, {
      id: 'date',
      header: 'Дата',
      cell: (info) => info.row.original.date || '—',
    }),
    columnHelper.accessor('state', {
      header: 'Состояние',
      cell: (info) => {
        const rawState = String(info.getValue() ?? '').trim()
        const tone = stateTone(rawState)
        return (
          <span
            className={`st-state-bar st-state-bar--${tone}`}
            data-state-tone={tone}
            title={rawState}
          >
            {formatState(rawState)}
          </span>
        )
      },
    }),
    columnHelper.accessor('party_name', {
      header: 'Контрагент',
      cell: (info) => (
        <span className="st-party-cell" title={String(info.getValue() ?? '')}>
          {info.getValue() || '—'}
        </span>
      ),
    }),
    columnHelper.accessor('party_inn', {
      header: 'ИНН',
      cell: (info) => info.getValue() || '—',
    }),
    columnHelper.display({
      id: 'actions',
      header: 'Действие',
      cell: (info) => (
        <button
          type="button"
          className="st-open-button"
          onClick={(event) => {
            event.stopPropagation()
            onSelect(info.row.original.id)
            onOpen(info.row.original.id)
          }}
          onDoubleClick={(event) => event.stopPropagation()}
        >
          Открыть
        </button>
      ),
    }),
  ]
}

// Смарт-таблица: поиск, сортировка, настройка колонок, фильтры и выбор строки.
export function SmartDocumentsTable({
  documents,
  loading = false,
  filters,
  onFiltersChange,
  columnVisibility,
  onColumnVisibilityChange,
  selectedId,
  onSelect,
  onOpen,
}: SmartDocumentsTableProps) {
  const [sorting, setSorting] = useState<SortingState>([{ id: 'date', desc: true }])
  const [filtersOpen, setFiltersOpen] = useState(false)

  const columns = useMemo(() => createColumns(onOpen, onSelect), [onOpen, onSelect])
  const filteredDocuments = useMemo(
    () => applySabyFilters(documents, filters),
    [documents, filters],
  )

  const table = useReactTable({
    data: filteredDocuments,
    columns,
    state: { sorting, columnVisibility },
    onSortingChange: setSorting,
    onColumnVisibilityChange: (updater) => {
      const next =
        typeof updater === 'function' ? updater(columnVisibility) : updater
      onColumnVisibilityChange(next)
    },
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
  })

  if (loading) {
    return <p className="mt-6 text-slate-600">Загрузка документов…</p>
  }

  return (
    <section className="st-shell">
      <div className="st-toolbar">
        <input
          type="search"
          className="st-input st-search"
          placeholder="Поиск по таблице…"
          value={filters.query}
          onChange={(event) => onFiltersChange({ ...filters, query: event.target.value })}
        />
        <ColumnConfig columns={table.getAllLeafColumns()} />
        <button
          type="button"
          className={
            hasActiveSabyFilters(filters)
              ? 'st-button st-button--active'
              : 'st-button'
          }
          onClick={() => setFiltersOpen((value) => !value)}
        >
          {filtersOpen ? 'Скрыть фильтры' : 'Показать фильтры'}
          {hasActiveSabyFilters(filters) ? ' •' : ''}
        </button>
        <span className="st-count">
          {filteredDocuments.length} из {documents.length}
        </span>
      </div>

      {filtersOpen && (
        <TableFiltersBar
          documents={documents}
          filters={filters}
          onFiltersChange={onFiltersChange}
        />
      )}

      {documents.length === 0 ? (
        <div className="st-empty">Документов за период нет.</div>
      ) : filteredDocuments.length === 0 ? (
        <div className="st-empty">Под текущие фильтры ничего не подходит.</div>
      ) : (
        <div className="st-wrapper">
          <table className="st-table">
            <thead>
              {table.getHeaderGroups().map((headerGroup) => (
                <tr key={headerGroup.id}>
                  {headerGroup.headers.map((header) => (
                    <th key={header.id} data-column={header.column.id}>
                      {header.isPlaceholder ? null : (
                        <div
                          className={
                            header.column.getCanSort() ? 'st-sortable' : undefined
                          }
                          onClick={header.column.getToggleSortingHandler()}
                        >
                          {flexRender(header.column.columnDef.header, header.getContext())}
                          {{
                            asc: ' ↑',
                            desc: ' ↓',
                          }[header.column.getIsSorted() as string] ?? null}
                        </div>
                      )}
                    </th>
                  ))}
                </tr>
              ))}
            </thead>
            <tbody>
              {table.getRowModel().rows.map((row) => {
                const isSelected = selectedId === row.original.id
                return (
                  <tr
                    key={row.id}
                    className={isSelected ? 'st-row-selected' : undefined}
                    onClick={() => onSelect(row.original.id)}
                    onDoubleClick={() => onOpen(row.original.id)}
                  >
                    {row.getVisibleCells().map((cell) => (
                      <td
                        key={cell.id}
                        data-column={cell.column.id}
                        data-label={String(cell.column.columnDef.header ?? '')}
                      >
                        {flexRender(cell.column.columnDef.cell, cell.getContext())}
                      </td>
                    ))}
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      <p className="st-hint">
        Один клик выделяет строку, двойной клик открывает карточку документа.
      </p>
    </section>
  )
}
