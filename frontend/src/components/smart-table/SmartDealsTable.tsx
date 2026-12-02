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
  onOpenTab: (id: number, tab: string) => void
}

const columnHelper = createColumnHelper<Deal>()

const OTHER_TAB_KEY = 'other'

interface DealDocumentsParts {
  // Разделы с загруженными файлами: подпись и число документов.
  filled: { key: string; label: string; count: number }[]
  // Документы без раздела («Другое») — имена файлов.
  unresolved: string[]
  // Разделы, в которых документов нет.
  empty: string[]
}

function splitDealDocuments(deal: Deal): DealDocumentsParts {
  const documents = deal.documents ?? {}
  const filled: { key: string; label: string; count: number }[] = []
  const empty: string[] = []

  for (const tab of SECTION_TABS) {
    const names = documents[tab.key] ?? []
    if (names.length > 0) {
      filled.push({ key: tab.key, label: tab.label, count: names.length })
    } else {
      empty.push(tab.label)
    }
  }

  return {
    filled,
    unresolved: documents[OTHER_TAB_KEY] ?? [],
    empty,
  }
}

// Колонка «Документы»: разделы с файлами, без имён файлов.
function FilledSectionsCell({
  deal,
  onOpenTab,
}: {
  deal: Deal
  onOpenTab: (tab: string) => void
}) {
  const { filled } = splitDealDocuments(deal)
  if (filled.length === 0) return <span className="st-deal-muted">—</span>

  return (
    <div className="st-deal-docs">
      {filled.map((section) => (
        <button
          key={section.key}
          type="button"
          className="st-deal-docs__label"
          title={`Открыть сделку на вкладке «${section.label}»`}
          onClick={(event) => {
            event.stopPropagation()
            onOpenTab(section.key)
          }}
          onDoubleClick={(event) => event.stopPropagation()}
        >
          <span className="st-deal-docs__dot" aria-hidden="true" />
          {section.label} ({section.count})
        </button>
      ))}
    </div>
  )
}

// Колонка «Не разобрано»: документы без раздела («Другое»).
function UnresolvedCell({ deal }: { deal: Deal }) {
  const { unresolved } = splitDealDocuments(deal)
  if (unresolved.length === 0) return <span className="st-deal-muted">—</span>

  return (
    <ul className="st-deal-docs__list">
      {unresolved.map((name, index) => (
        <li key={index} className="st-deal-docs__item" title={name}>
          {name}
        </li>
      ))}
    </ul>
  )
}

// Колонка «Нет документов»: разделы без загруженных файлов.
function EmptySectionsCell({ deal }: { deal: Deal }) {
  const { empty } = splitDealDocuments(deal)
  if (empty.length === 0) return <span className="st-deal-muted">—</span>

  return (
    <ul className="st-deal-empty-list">
      {empty.map((label) => (
        <li key={label} className="st-deal-empty-item">
          {label}
        </li>
      ))}
    </ul>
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
      id: 'documents',
      header: 'Документы',
      cell: (info) => (
        <FilledSectionsCell
          deal={info.row.original}
          onOpenTab={(tab) => onOpenTab(info.row.original.id, tab)}
        />
      ),
    }),
    columnHelper.display({
      id: 'unresolved',
      header: 'Не разобрано',
      cell: (info) => <UnresolvedCell deal={info.row.original} />,
    }),
    columnHelper.display({
      id: 'empty',
      header: 'Нет документов',
      cell: (info) => <EmptySectionsCell deal={info.row.original} />,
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
  onOpenTab,
}: SmartDealsTableProps) {
  const [sorting, setSorting] = useState<SortingState>([{ id: 'created_at', desc: true }])
  const [columnVisibility, setColumnVisibility] = useState<VisibilityState>({
    updated_at: false,
  })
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
    </section>
  )
}
