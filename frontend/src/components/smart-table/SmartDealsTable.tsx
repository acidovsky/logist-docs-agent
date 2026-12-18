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
  formatShortName,
  formatUploadedAt,
  getDealStatusLabel,
  SECTION_TABS,
  type Deal,
  type Status,
} from '../../api/types'
import { TRANSPORT_DOC_LABELS } from '../../api/transport'
import { ColumnConfig } from './ColumnConfig'
import { DealFiltersBar } from './DealFiltersBar'
import { applyDealFilters, type DealTableFilters } from './dealFilters'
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
  // Клик по бейджу проблем: открыть заказ сразу на разделе с первой ошибкой
  // и раскрытым списком ошибок.
  onOpenProblems?: (id: number, tab: string) => void
  statuses?: Status[]
  onRollback?: (deal: Deal, prev: Status) => void
}

const columnHelper = createColumnHelper<Deal>()

// Дата и время компактно в две строки: дата сверху, время мельче снизу.
function DateTimeCell({ value }: { value: string }) {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return <>{formatUploadedAt(value)}</>
  return (
    <div className="whitespace-nowrap leading-tight">
      <div>{date.toLocaleDateString('ru-RU')}</div>
      <div className="text-xs text-slate-500">
        {date.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' })}
      </div>
    </div>
  )
}

const TRANSPORT_SHORT_LABELS: Record<string, string> = {
  EZZ: 'ЭЗЗ',
  EPL: 'ПЛ',
  ETRN: 'ЭТрН',
  PE: 'ПЭ',
  ER: 'ЭР',
  DO: 'ДО',
}

function transportStatusText(status: string): string {
  if (status === 'sent_to_saby') return 'Отправлен'
  if (status === 'corrected') return 'Корректировка'
  return 'Создан'
}

// Колонка «Транспортные документы»: что нужно по сценарию и что уже есть.
function DealTransportCell({
  deal,
  onOpen,
}: {
  deal: Deal
  onOpen: () => void
}) {
  const required = deal.required_transport_types ?? []
  const docs = deal.transport_documents ?? []
  if (required.length === 0) return <span className="st-deal-muted">—</span>
  // Показываем только имеющиеся документы: отсутствующие не занимают место.
  const presentTypes = required.filter((type) =>
    docs.some((doc) => doc.doc_type === type),
  )
  if (presentTypes.length === 0) {
    return (
      <button
        type="button"
        className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-600 hover:border-blue-400 hover:text-blue-700"
        title="Транспортных документов пока нет — открыть заказ и создать"
        onClick={(event) => {
          event.stopPropagation()
          onOpen()
        }}
        onDoubleClick={(event) => event.stopPropagation()}
      >
        + Создать
      </button>
    )
  }
  return (
    <div className="st-deal-pills">
      {presentTypes.map((type) => {
        const typeDocs = docs.filter((doc) => doc.doc_type === type)
        const latest = typeDocs[typeDocs.length - 1]
        const short = TRANSPORT_SHORT_LABELS[type] ?? type
        const pillClass = !latest
          ? 'st-state-bar--warm'
          : latest.status === 'sent_to_saby'
            ? 'st-state-bar--done'
            : latest.status === 'corrected'
              ? 'st-state-bar--warm'
              : 'st-state-bar--neutral'
        const title = latest
          ? `${TRANSPORT_DOC_LABELS[type] ?? type}: ${transportStatusText(latest.status)}${latest.number ? ` № ${latest.number}` : ''} · ${formatUploadedAt(latest.created_at)}`
          : `${TRANSPORT_DOC_LABELS[type] ?? type}: нет — нужен по сценарию перевозки`
        return (
          <button
            key={type}
            type="button"
            className={`st-state-bar ${pillClass} st-deal-pill`}
            title={title}
            onClick={(event) => {
              event.stopPropagation()
              onOpen()
            }}
            onDoubleClick={(event) => event.stopPropagation()}
          >
            {latest
              ? `${short}${typeDocs.length > 1 ? ` ×${typeDocs.length}` : ''}`
              : `${short} — нет`}
          </button>
        )
      })}
    </div>
  )
}

// Следующее действие по статусу сделки.
function nextStepFor(deal: Deal): { label: string; tab: string } | null {
  switch (deal.status_code) {
    case 'open':
      return { label: 'Подобрать контрагента', tab: 'counterparties' }
    case 'expeditor_docs':
      return { label: 'ПЭ и ЭР', tab: 'counterparties' }
    case 'carrier_invited':
      return { label: 'Поехали', tab: 'drivers' }
    case 'carrier_confirmed':
      return { label: 'Маршрут', tab: 'route' }
    case 'approved':
      return { label: 'Груз', tab: 'cargo' }
    case 'cargo_sent':
      return { label: 'Отследить груз', tab: 'route' }
    case 'unloading':
      return { label: 'Приёмка груза', tab: 'cargo' }
    case 'etrn_sent':
      return { label: 'ЭТрН отправлен', tab: 'transportations' }
    default:
      return null
  }
}

// Колонка «Следующий шаг»: контекстная кнопка и откат на статус назад.
function DealNextStepCell({
  deal,
  statuses,
  onOpenTab,
  onRollback,
}: {
  deal: Deal
  statuses: Status[]
  onOpenTab: (tab: string) => void
  onRollback?: (deal: Deal, prev: Status) => void
}) {
  const step = nextStepFor(deal)
  const sorted = [...statuses].sort(
    (a, b) => a.sort_order - b.sort_order || a.id - b.id,
  )
  const index = sorted.findIndex((status) => status.id === deal.status_id)
  const prev = index > 0 ? sorted[index - 1] : null
  const statusColor =
    deal.status_color || (deal.status === 'complete' ? '#16a34a' : '#f59e0b')
  const statusLabel = deal.status_name || getDealStatusLabel(deal.status)
  if (!step && !prev) {
    return (
      <span
        className="st-state-bar"
        style={{
          borderColor: statusColor,
          backgroundColor: `${statusColor}1a`,
          color: statusColor,
        }}
      >
        {statusLabel}
      </span>
    )
  }
  return (
    <div className="flex flex-col items-start gap-1">
      {step && (
        <button
          type="button"
          className="st-deal-nextstep group flex w-full items-center justify-between gap-2 rounded-lg border px-2.5 py-1.5 text-left text-xs font-semibold shadow-sm transition-colors"
          style={{
            borderColor: statusColor,
            backgroundColor: `${statusColor}26`,
            color: statusColor,
          }}
          title={`${statusLabel}: ${step.label}`}
          onClick={(event) => {
            event.stopPropagation()
            onOpenTab(step.tab)
          }}
          onDoubleClick={(event) => event.stopPropagation()}
        >
          <span>{step.label}</span>
          <span
            aria-hidden="true"
            className="text-base leading-none transition-transform group-hover:translate-x-0.5"
          >
            →
          </span>
        </button>
      )}
      {prev && onRollback && (
        <button
          type="button"
          className="text-xs text-slate-500 hover:text-slate-800 hover:underline"
          title={`Вернуть в статус «${prev.name}»`}
          onClick={(event) => {
            event.stopPropagation()
            onRollback(deal, prev)
          }}
          onDoubleClick={(event) => event.stopPropagation()}
        >
          ↩ Отменить
        </button>
      )}
    </div>
  )
}

// Иконка раздела для списка сделок: грузовик, корона заказчика, руль
// водителя, машина, груз, маршрут, деньги, календарь событий.
function SectionIcon({ kind }: { kind: string }) {
  const common = {
    fill: 'none',
    stroke: 'currentColor',
    strokeWidth: 1.8,
    strokeLinecap: 'round' as const,
    strokeLinejoin: 'round' as const,
    viewBox: '0 0 24 24',
    className: 'mt-0.5 h-4 w-4 shrink-0 text-slate-500',
    'aria-hidden': true,
  }
  switch (kind) {
    case 'transportations':
      return (
        <svg {...common}>
          <path d="M2 5h11v10H2z" />
          <path d="M13 9h4.2L21 13v2h-8z" />
          <circle cx="6.5" cy="17.5" r="1.7" />
          <circle cx="16.8" cy="17.5" r="1.7" />
        </svg>
      )
    case 'counterparties':
      return (
        <svg {...common}>
          <path d="M3 8l4.5 3.5L12 5l4.5 6.5L21 8l-1.6 9H4.6L3 8z" />
          <path d="M5 20h14" />
        </svg>
      )
    case 'drivers':
      return (
        <svg {...common}>
          <circle cx="12" cy="12" r="9" />
          <circle cx="12" cy="12" r="3" />
          <path d="M12 15v6M9.2 10.8L3.6 9M14.8 10.8L20.4 9" />
        </svg>
      )
    case 'vehicles':
      return (
        <svg {...common}>
          <path d="M5 12l1.7-5h10.6L19 12" />
          <rect x="3" y="12" width="18" height="5" rx="1" />
          <circle cx="7.5" cy="17.5" r="1.6" />
          <circle cx="16.5" cy="17.5" r="1.6" />
        </svg>
      )
    case 'cargo':
      return (
        <svg {...common}>
          <path d="M12 3l8 4v10l-8 4-8-4V7l8-4z" />
          <path d="M4 7l8 4 8-4" />
          <path d="M12 11v10" />
        </svg>
      )
    case 'route':
      return (
        <svg {...common}>
          <circle cx="6" cy="19" r="2.5" />
          <circle cx="18" cy="5" r="2.5" />
          <path d="M8.5 19H15a3 3 0 0 0 0-6H9a3 3 0 0 1 0-6h.5" />
        </svg>
      )
    case 'cost':
      return (
        <svg {...common}>
          <rect x="3" y="6" width="18" height="12" rx="2" />
          <circle cx="12" cy="12" r="3" />
        </svg>
      )
    case 'events':
      return (
        <svg {...common}>
          <rect x="3" y="5" width="18" height="16" rx="2" />
          <path d="M3 10h18M8 3v4M16 3v4" />
        </svg>
      )
    default:
      return (
        <svg {...common} fill="currentColor" stroke="none">
          <circle cx="5" cy="12" r="1.8" />
          <circle cx="12" cy="12" r="1.8" />
          <circle cx="19" cy="12" r="1.8" />
        </svg>
      )
  }
}

// Одна колонка раздела: иконка и сами данные (имена, госномер, груз…).
function DealSectionCell({
  deal,
  tabKey,
  tabLabel,
  onOpenTab,
}: {
  deal: Deal
  tabKey: string
  tabLabel: string
  onOpenTab: (tab: string) => void
}) {
  const count = deal.tab_counts?.[tabKey] ?? 0
  // Транспорт: «Требуется: тент → Назначен: Свой (А123ВС)» поверх обычных строк.
  if (tabKey === 'vehicles' && deal.transport_summary) {
    const [requiredPart, assignedPart] = deal.transport_summary.split(' → ')
    const assignedCount = deal.tab_counts?.['vehicles'] ?? 0
    return (
      <button
        type="button"
        className="flex min-w-0 items-start gap-1.5 rounded-md px-1 py-0.5 text-left text-xs hover:bg-slate-100"
        title={deal.transport_summary}
        onClick={(event) => {
          event.stopPropagation()
          onOpenTab(assignedCount > 0 ? 'vehicles' : 'vehicle_requirements')
        }}
        onDoubleClick={(event) => event.stopPropagation()}
      >
        <span className="min-w-0 leading-snug text-slate-800">
          {requiredPart}
          {assignedPart && (
            <>
              <br />
              <span className="text-slate-500">→ {assignedPart}</span>
            </>
          )}
        </span>
      </button>
    )
  }
  if (count === 0) return <span className="st-deal-muted">—</span>
  const items = deal.section_items?.[tabKey] ?? []
  const text = items.join(', ')
  return (
    <button
      type="button"
      className="flex min-w-0 items-start gap-1.5 rounded-md px-1 py-0.5 text-left text-xs hover:bg-slate-100"
      title={`${tabLabel} (${count})${text ? `: ${text}` : ''}`}
      onClick={(event) => {
        event.stopPropagation()
        onOpenTab(tabKey)
      }}
      onDoubleClick={(event) => event.stopPropagation()}
    >
      <span className="min-w-0 leading-snug text-slate-800">
        {text || count}
      </span>
    </button>
  )
}

// Колонки смарт-таблицы сделок.
function createColumns(
  onOpen: (id: number) => void,
  onOpenTab: (id: number, tab: string) => void,
  statuses: Status[],
  onRollback?: (deal: Deal, prev: Status) => void,
  onOpenProblems?: (id: number, tab: string) => void,
): ColumnDef<Deal, unknown>[] {
  return [
    columnHelper.display({
      id: 'next_step',
      header: 'Статус · следующий шаг',
      cell: (info) => (
        <DealNextStepCell
          deal={info.row.original}
          statuses={statuses}
          onOpenTab={(tab) => onOpenTab(info.row.original.id, tab)}
          onRollback={onRollback}
        />
      ),
    }),
    columnHelper.accessor('created_at', {
      header: 'Создан',
      cell: (info) => <DateTimeCell value={info.getValue()} />,
    }),
    columnHelper.accessor('title', {
      header: 'Название',
      cell: (info) => {
        const deal = info.row.original
        const problems = deal.problems_count ?? 0
        const formatProblems = deal.format_problems_count ?? 0
        // problems_count на бэке — сумма ошибок формата и пустых полей.
        const emptyProblems = Math.max(0, problems - formatProblems)
        return (
          <span className="flex flex-col items-start gap-1">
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
              {info.row.original.number ? `#${info.row.original.number} ` : ''}
              {info.getValue() || '—'}
            </button>
            {deal.is_new && (
              <span
                title="Новая заявка из Saby: ещё никому не назначена"
                className="rounded-full bg-emerald-600 px-2 py-0.5 text-[11px] font-bold tracking-wide text-white"
              >
                новый
              </span>
            )}
            {problems > 0 && (
              <button
                type="button"
                title={[
                  formatProblems > 0
                    ? `Ошибок формата: ${formatProblems}`
                    : '',
                  emptyProblems > 0
                    ? `Не заполнено ключевых полей: ${emptyProblems}`
                    : '',
                  'Нажмите — откроется раздел с первой проблемой.',
                ]
                  .filter(Boolean)
                  .join(' ')}
                onClick={(event) => {
                  event.stopPropagation()
                  const tab = deal.first_problem_tab ?? ''
                  if (onOpenProblems) {
                    onOpenProblems(deal.id, tab)
                  } else if (tab) {
                    onOpenTab(deal.id, tab)
                  } else {
                    onOpen(deal.id)
                  }
                }}
                onDoubleClick={(event) => event.stopPropagation()}
                className="flex min-h-9 flex-wrap items-center gap-1 text-xs font-bold"
              >
                {formatProblems > 0 && (
                  <span className="rounded-full bg-red-100 px-2.5 py-1 text-red-700 shadow-sm">
                    ⛔ ошибки: {formatProblems}
                  </span>
                )}
                {emptyProblems > 0 && (
                  <span className="rounded-full bg-amber-100 px-2.5 py-1 text-amber-800 shadow-sm">
                    ? вопросы: {emptyProblems}
                  </span>
                )}
                <span aria-hidden="true">→</span>
              </button>
            )}
          </span>
        )
      },
    }),
    columnHelper.accessor('owner_email', {
      header: 'Владелец',
      cell: (info) => {
        const deal = info.row.original
        const short = deal.is_owner
          ? 'Вы'
          : formatShortName(deal.owner_name || deal.owner_email || '—')
        return (
          <span className="st-deal-owner" title={deal.owner_email || ''}>
            {short}
          </span>
        )
      },
    }),
    columnHelper.accessor('updated_at', {
      header: 'Обновлён',
      cell: (info) => <DateTimeCell value={info.getValue()} />,
    }),
    // Требование к транспорту отдельной колонкой не показываем — оно уже
    // в сводке колонки «Транспорт» (transport_summary).
    ...SECTION_TABS.filter((tab) => tab.key !== 'vehicle_requirements').map((tab) =>
      columnHelper.display({
        id: `section_${tab.key}`,
        header: () => (
          <span className="flex flex-col items-center justify-center gap-0.5 p-1">
            <SectionIcon kind={tab.key} />
            <span className="text-[11px] font-medium leading-tight text-slate-600">
              {tab.label}
            </span>
          </span>
        ),
        cell: (info) => (
          <DealSectionCell
            deal={info.row.original}
            tabKey={tab.key}
            tabLabel={tab.label}
            onOpenTab={(openTab) => onOpenTab(info.row.original.id, openTab)}
          />
        ),
      }),
    ),
    columnHelper.display({
      id: 'transport_documents',
      header: () => (
        <span className="leading-tight">
          Транспортные
          <br />
          документы
        </span>
      ),
      cell: (info) => (
        <DealTransportCell
          deal={info.row.original}
          onOpen={() => onOpen(info.row.original.id)}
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
  onOpenProblems,
  statuses = [],
  onRollback,
}: SmartDealsTableProps) {
  const [sorting, setSorting] = useState<SortingState>([{ id: 'created_at', desc: true }])
  const [selectedId, setSelectedId] = useState<number | null>(null)

  const columns = useMemo(
    () => createColumns(onOpen, onOpenTab, statuses, onRollback, onOpenProblems),
    [onOpen, onOpenTab, statuses, onRollback, onOpenProblems],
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
          placeholder="Поиск по заказам…"
          value={filters.query}
          onChange={(event) => onFiltersChange({ ...filters, query: event.target.value })}
        />
        <ColumnConfig columns={table.getAllLeafColumns()} />
        <span className="st-count">
          {filteredDeals.length} из {deals.length}
        </span>
      </div>

      <DealFiltersBar
        filters={filters}
        onFiltersChange={onFiltersChange}
        statusOptions={statusOptions}
      />

      {deals.length === 0 ? (
        <div className="st-empty">Заказов нет.</div>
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
                        data-label={
                          typeof cell.column.columnDef.header === 'string'
                            ? cell.column.columnDef.header
                            : cell.column.id === 'transport_documents'
                              ? 'Транспортные документы'
                              : (SECTION_TABS.find(
                                  (tab) => `section_${tab.key}` === cell.column.id,
                                )?.label ?? cell.column.id)
                        }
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
