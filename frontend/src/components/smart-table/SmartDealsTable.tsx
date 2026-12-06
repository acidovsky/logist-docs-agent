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
import { FinancialChainProgress } from '../FinancialChain'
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
  // Видимость колонок хранится на странице, чтобы сохранять её в профиле.
  columnVisibility: VisibilityState
  onColumnVisibilityChange: (next: VisibilityState) => void
  onOpen: (id: number) => void
  onOpenTab: (id: number, tab: string) => void
}

const columnHelper = createColumnHelper<Deal>()

const OTHER_TAB_KEY = 'other'

// Колонка «Документы»: все разделы в виде батончиков, как у статусов.
// Зелёные — есть документы (с числом), серые — документов нет.
function DealDocumentsCell({
  deal,
  onOpenTab,
}: {
  deal: Deal
  onOpenTab: (tab: string) => void
}) {
  const documents = deal.documents ?? {}
  const filled: { key: string; label: string; count: number }[] = []
  const empty: string[] = []

  for (const tab of SECTION_TABS) {
    const count = (documents[tab.key] ?? []).length
    if (count > 0) {
      filled.push({ key: tab.key, label: tab.label, count })
    } else {
      empty.push(tab.label)
    }
  }
  const otherCount = (documents[OTHER_TAB_KEY] ?? []).length

  if (filled.length === 0 && empty.length === 0 && otherCount === 0) {
    return <span className="st-deal-muted">—</span>
  }

  return (
    <div className="st-deal-pills">
      {filled.map((section) => (
        <button
          key={section.key}
          type="button"
          className="st-state-bar st-state-bar--done st-deal-pill"
          title={`Открыть сделку на вкладке «${section.label}»`}
          onClick={(event) => {
            event.stopPropagation()
            onOpenTab(section.key)
          }}
          onDoubleClick={(event) => event.stopPropagation()}
        >
          {section.label} ({section.count})
        </button>
      ))}
      {otherCount > 0 && (
        <button
          type="button"
          className="st-state-bar st-state-bar--warm st-deal-pill"
          title="Открыть сделку на вкладке «Другое»"
          onClick={(event) => {
            event.stopPropagation()
            onOpenTab(OTHER_TAB_KEY)
          }}
          onDoubleClick={(event) => event.stopPropagation()}
        >
          Другое ({otherCount})
        </button>
      )}
      {empty.map((label) => (
        <span
          key={label}
          className="st-state-bar st-state-bar--neutral st-deal-pill"
        >
          {label}
        </span>
      ))}
    </div>
  )
}

// Колонки смарт-таблицы сделок.
function createColumns(
  onOpen: (id: number) => void,
  onOpenTab: (id: number, tab: string) => void,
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
    columnHelper.accessor('status_name', {
      header: 'Статус',
      cell: (info) => {
        const deal = info.row.original
        const color =
          deal.status_color || (deal.status === 'complete' ? '#16a34a' : '#f59e0b')
        const label = deal.status_name || getDealStatusLabel(deal.status)
        return (
          <span
            className="st-state-bar"
            style={{
              borderColor: color,
              backgroundColor: `${color}1a`,
              color,
            }}
          >
            {label}
          </span>
        )
      },
    }),
    columnHelper.accessor('financial_chain', {
      header: 'Финансовая цепочка',
      enableSorting: false,
      cell: (info) => <FinancialChainProgress steps={info.getValue() ?? []} />,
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
      id: 'documents',
      header: 'Документы',
      cell: (info) => (
        <DealDocumentsCell
          deal={info.row.original}
          onOpenTab={(tab) => onOpenTab(info.row.original.id, tab)}
        />
      ),
    }),
  ]
}

// Смарт-таблица сделок: поиск, сортировка, фильтры и настройка колонок.
export function SmartDealsTable({
  deals,
  loading = false,
  filters,
  onFiltersChange,
  columnVisibility,
  onColumnVisibilityChange,
  onOpen,
  onOpenTab,
}: SmartDealsTableProps) {
  const [sorting, setSorting] = useState<SortingState>([{ id: 'created_at', desc: true }])
  const [filtersOpen, setFiltersOpen] = useState(false)
  const [selectedId, setSelectedId] = useState<number | null>(null)

  const columns = useMemo(
    () => createColumns(onOpen, onOpenTab),
    [onOpen, onOpenTab],
  )
  const filteredDeals = useMemo(
    () => applyDealFilters(deals, filters),
    [deals, filters],
  )
  // Варианты фильтра по статусу собираются из загруженных сделок, чтобы
  // кастомные статусы появлялись автоматически.
  const statusOptions = useMemo(() => {
    const options = new Map<string, string>()
    for (const deal of deals) {
      const key = String(deal.status_id ?? deal.status)
      if (!options.has(key)) {
        options.set(key, deal.status_name || getDealStatusLabel(deal.status))
      }
    }
    return [...options.entries()]
  }, [deals])

  const table = useReactTable({
    data: filteredDeals,
    columns,
    state: { sorting, columnVisibility },
    onSortingChange: setSorting,
    onColumnVisibilityChange: (updater) => {
      // TanStack передаёт функцию или готовый объект — повторяем его логику.
      const next =
        typeof updater === 'function' ? updater(columnVisibility) : updater
      onColumnVisibilityChange(next)
    },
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
        <DealFiltersBar
          filters={filters}
          onFiltersChange={onFiltersChange}
          statusOptions={statusOptions}
        />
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
    </section>
  )
}
