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
import {
  formatUploadedAt,
  getDealStatusLabel,
  SECTION_TABS,
  type Deal,
} from '../../api/types'
import { ColumnConfig } from './ColumnConfig'
import { DealFiltersBar } from './DealFiltersBar'
import {
  applyDealFilters,
  hasActiveDealFilters,
  type DealTableFilters,
} from './dealFilters'
import './smart-table.css'

interface SmartDealsTableProps {
  deals: Deal[]
  loading?: boolean
  filters: DealTableFilters
  onFiltersChange: (next: DealTableFilters) => void
  onOpen: (id: number) => void
  onDelete: (id: number) => void
}

const columnHelper = createColumnHelper<Deal>()

// Компактный список заполненных разделов сделки.
function DealSections({ deal }: { deal: Deal }) {
  const filled = SECTION_TABS.filter((tab) => (deal.tab_counts?.[tab.key] ?? 0) > 0)
  const otherCount = deal.other_count ?? 0

  if (filled.length === 0 && otherCount === 0) {
    return <span className="st-deal-muted">—</span>
  }

  const visible = filled.slice(0, 3)
  const rest = filled.length - visible.length
  const tooltip = filled
    .map((tab) => `${tab.label}: ${deal.tab_counts[tab.key]}`)
    .join('; ')

  return (
    <span className="st-deal-sections" title={tooltip || undefined}>
      {visible.map((tab) => (
        <span key={tab.key} className="st-deal-badge">
          {tab.label}
        </span>
      ))}
      {rest > 0 && <span className="st-deal-badge st-deal-badge--muted">+{rest}</span>}
      {otherCount > 0 && (
        <span className="st-deal-badge st-deal-badge--danger">Другое {otherCount}</span>
      )}
    </span>
  )
}

// Колонки смарт-таблицы сделок.
function createColumns(
  onOpen: (id: number) => void,
  onDelete: (id: number) => void,
): ColumnDef<Deal, unknown>[] {
  return [
    columnHelper.accessor('title', {
      header: 'Название',
      cell: (info) => (
        <button
          type="button"
          className="st-deal-title"
          title={info.getValue() || ''}
          onClick={(event) => {
            event.stopPropagation()
            onOpen(info.row.original.id)
          }}
          onDoubleClick={(event) => event.stopPropagation()}
        >
          {info.getValue() || '—'}
        </button>
      ),
    }),
    columnHelper.accessor('status', {
      header: 'Статус',
      cell: (info) => {
        const status = info.getValue()
        return (
          <span
            className={
              status === 'complete'
                ? 'st-state-bar st-state-bar--done'
                : 'st-state-bar st-state-bar--progress'
            }
          >
            {getDealStatusLabel(status)}
          </span>
        )
      },
    }),
    columnHelper.accessor('owner_email', {
      header: 'Владелец',
      cell: (info) => (
        <span className="st-deal-owner" title={info.getValue() || ''}>
          {info.row.original.is_owner ? 'Вы' : info.getValue() || '—'}
        </span>
      ),
    }),
    columnHelper.accessor('created_at', {
      header: 'Создана',
      cell: (info) => formatUploadedAt(info.getValue()),
    }),
    columnHelper.accessor('updated_at', {
      header: 'Обновлена',
      cell: (info) => formatUploadedAt(info.getValue()),
    }),
    columnHelper.display({
      id: 'sections',
      header: 'Разделы',
      cell: (info) => <DealSections deal={info.row.original} />,
    }),
    columnHelper.display({
      id: 'actions',
      header: 'Действия',
      enableHiding: false,
      cell: (info) => {
        const deal = info.row.original
        return (
          <span className="st-deal-actions">
            <button
              type="button"
              className="st-open-button"
              onClick={(event) => {
                event.stopPropagation()
                onOpen(deal.id)
              }}
              onDoubleClick={(event) => event.stopPropagation()}
            >
              Открыть
            </button>
            {deal.is_owner && (
              <button
                type="button"
                className="st-delete-button"
                onClick={(event) => {
                  event.stopPropagation()
                  onDelete(deal.id)
                }}
                onDoubleClick={(event) => event.stopPropagation()}
              >
                Удалить
              </button>
            )}
          </span>
        )
      },
    }),
  ]
}

// Смарт-таблица сделок: поиск, сортировка, фильтры и настройка колонок.
export function SmartDealsTable({
  deals,
  loading = false,
  filters,
  onFiltersChange,
  onOpen,
  onDelete,
}: SmartDealsTableProps) {
  const [sorting, setSorting] = useState<SortingState>([{ id: 'created_at', desc: true }])
  const [columnVisibility, setColumnVisibility] = useState<VisibilityState>({
    updated_at: false,
  })
  const [filtersOpen, setFiltersOpen] = useState(false)
  const [selectedId, setSelectedId] = useState<number | null>(null)

  const columns = useMemo(() => createColumns(onOpen, onDelete), [onOpen, onDelete])
  const filteredDeals = useMemo(
    () => applyDealFilters(deals, filters),
    [deals, filters],
  )

  const table = useReactTable({
    data: filteredDeals,
    columns,
    state: { sorting, columnVisibility },
    onSortingChange: setSorting,
    onColumnVisibilityChange: setColumnVisibility,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
  })

  if (loading) {
    return <p className="mt-6 text-slate-600">Загрузка сделок…</p>
  }

  return (
    <section className="st-shell">
      <div className="st-toolbar">
        <input
          type="search"
          className="st-input st-search"
          placeholder="Поиск по сделкам…"
          value={filters.query}
          onChange={(event) => onFiltersChange({ ...filters, query: event.target.value })}
        />
        <ColumnConfig columns={table.getAllLeafColumns()} />
        <button
          type="button"
          className={
            hasActiveDealFilters(filters)
              ? 'st-button st-button--active'
              : 'st-button'
          }
          onClick={() => setFiltersOpen((value) => !value)}
        >
          {filtersOpen ? 'Скрыть фильтры' : 'Показать фильтры'}
          {hasActiveDealFilters(filters) ? ' •' : ''}
        </button>
        <span className="st-count">
          {filteredDeals.length} из {deals.length}
        </span>
      </div>

      {filtersOpen && (
        <DealFiltersBar filters={filters} onFiltersChange={onFiltersChange} />
      )}

      {deals.length === 0 ? (
        <div className="st-empty">Сделок нет.</div>
      ) : filteredDeals.length === 0 ? (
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
                    onClick={() => setSelectedId(row.original.id)}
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
        Один клик выделяет строку, двойной клик открывает сделку.
      </p>
    </section>
  )
}
