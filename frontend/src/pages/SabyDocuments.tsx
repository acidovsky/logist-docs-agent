import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { VisibilityState } from '@tanstack/react-table'
import { getErrorMessage } from '../api/client'
import {
  getSabyDocuments,
  getSabyTypes,
  importSabyForwarderOrders,
} from '../api/deals'
import { getMySettings, saveMySettings } from '../api/settings'
import type { SabyTypeSummary } from '../api/types'
import AnimatedDots from '../components/AnimatedDots'
import { SmartDocumentsTable } from '../components/smart-table/SmartDocumentsTable'
import {
  createEmptySabyFilters,
  parseSabyFilters,
  serializeSabyFilters,
  type SabyTableFilters,
} from '../components/smart-table/tableFilters'

// Колонки Saby, скрытые по умолчанию; профиль пользователя их переопределяет.
// «Тип» (type_name) виден по умолчанию.
const DEFAULT_COLUMNS: VisibilityState = {
  number: false,
  party_inn: false,
  actions: false,
}

// Документы Saby в браузере считаем свежими несколько минут: повторный
// заход на страницу не ждёт сеть (бэкенд дополнительно кэширует в БД).
const SABY_STALE_MS = 5 * 60 * 1000

// Страница просмотра документов Saby, доступных компании.
export default function SabyDocuments() {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [selectedType, setSelectedType] = useState<string>('')
  const [selectedRowId, setSelectedRowId] = useState<string | null>(null)
  const [filters, setFilters] = useState<SabyTableFilters>(() => createEmptySabyFilters())
  const [columnVisibility, setColumnVisibility] =
    useState<VisibilityState>(DEFAULT_COLUMNS)
  const hydratedRef = useRef(false)
  const forwarderCheckedRef = useRef(false)
  const [forwarderMessage, setForwarderMessage] = useState('')
  const saveTimerRef = useRef<number | undefined>(undefined)

  // При заходе на страницу проверяем Saby на новые поручения экспедитору:
  // по каждому новому поручению создаётся заказ (повторный заход дублей не даёт).
  useEffect(() => {
    if (forwarderCheckedRef.current) return
    forwarderCheckedRef.current = true
    void importSabyForwarderOrders()
      .then((result) => {
        if (result.created > 0) {
          setForwarderMessage(
            `По новым поручениям экспедитору создано заказов: ${result.created}.`,
          )
          queryClient.invalidateQueries({ queryKey: ['deals'] })
          queryClient.invalidateQueries({ queryKey: ['deals-trash'] })
        }
      })
      .catch(() => {
        // Проверка не должна мешать просмотру документов Saby.
      })
  }, [queryClient])

  // Настройки отображения сохраняются в профиле пользователя на бэкенде.
  const settingsQuery = useQuery({
    queryKey: ['user-settings'],
    queryFn: getMySettings,
    staleTime: Infinity,
  })
  const settingsMutation = useMutation({
    mutationFn: saveMySettings,
    // Кеш получает объединённые настройки, чтобы возврат на страницу
    // не откатил только что изменённые фильтры и колонки.
    onSuccess: (data) => queryClient.setQueryData(['user-settings'], data),
    onError: () => undefined,
  })

  useEffect(() => {
    if (!settingsQuery.data || hydratedRef.current) return
    hydratedRef.current = true
    const saved = settingsQuery.data.saby
    if (saved?.filters) setFilters(parseSabyFilters(saved.filters))
    if (saved?.columns) setColumnVisibility({ ...DEFAULT_COLUMNS, ...saved.columns })
  }, [settingsQuery.data])

  useEffect(() => () => window.clearTimeout(saveTimerRef.current), [])

  function persistSettings(
    nextFilters: SabyTableFilters,
    nextColumns: VisibilityState,
  ): void {
    window.clearTimeout(saveTimerRef.current)
    saveTimerRef.current = window.setTimeout(() => {
      settingsMutation.mutate({
        saby: {
          filters: serializeSabyFilters(nextFilters),
          columns: { ...nextColumns },
        },
      })
    }, 400)
  }

  function handleFiltersChange(next: SabyTableFilters): void {
    setFilters(next)
    if (hydratedRef.current) persistSettings(next, columnVisibility)
  }

  function handleColumnsChange(next: VisibilityState): void {
    setColumnVisibility(next)
    if (hydratedRef.current) persistSettings(filters, next)
  }

  const typesQuery = useQuery({
    queryKey: ['saby-types'],
    queryFn: () => getSabyTypes(),
    staleTime: SABY_STALE_MS,
  })

  const documentsQuery = useQuery({
    queryKey: ['saby-documents', selectedType],
    queryFn: () => getSabyDocuments(selectedType ? { type: selectedType } : {}),
    staleTime: SABY_STALE_MS,
  })

  // «Обновить» принудительно перезагружает данные из SBI, минуя кэш.
  const refreshMutation = useMutation({
    mutationFn: async () => {
      const types = await getSabyTypes({ refresh: true })
      const docs = await getSabyDocuments(
        selectedType ? { type: selectedType, refresh: true } : { refresh: true },
      )
      return { types, docs }
    },
    onSuccess: ({ types, docs }) => {
      queryClient.setQueryData(['saby-types'], types)
      queryClient.setQueryData(['saby-documents', selectedType], docs)
    },
  })

  return (
    <section>
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">Документы Saby</h1>
          <p className="mt-1 text-sm text-slate-500">
            Документы, доступные вашей компании через API Saby (СБИС).
          </p>
          {forwarderMessage && (
            <p role="status" className="mt-1 text-sm font-medium text-emerald-700">
              {forwarderMessage}
            </p>
          )}
        </div>
        <button
          type="button"
          onClick={() => refreshMutation.mutate()}
          disabled={refreshMutation.isPending}
          className="rounded border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50 disabled:opacity-50"
        >
          {refreshMutation.isPending ? (
            <>
              ⏳ Обновляем
              <AnimatedDots />
            </>
          ) : (
            'Обновить'
          )}
        </button>
      </div>

      {typesQuery.isLoading && <p className="mt-6 text-slate-600">Загрузка типов документов…</p>}
      {typesQuery.isError && (
        <p className="mt-6 text-red-600">{getErrorMessage(typesQuery.error)}</p>
      )}
      {refreshMutation.isError && (
        <p className="mt-6 text-red-600">{getErrorMessage(refreshMutation.error)}</p>
      )}

      {typesQuery.isSuccess && (
        <div className="mt-6">
          <div className="flex flex-wrap gap-2">
            <TypeChip
              label="Все документы"
              count={documentsQuery.data?.length ?? 0}
              active={selectedType === ''}
              onClick={() => {
                setSelectedType('')
                setSelectedRowId(null)
              }}
            />
            {typesQuery.data.map((item: SabyTypeSummary) => (
              <TypeChip
                key={item.code}
                label={item.name}
                count={item.documents_count}
                active={selectedType === item.code}
                onClick={() => {
                  setSelectedType(item.code)
                  setSelectedRowId(null)
                }}
              />
            ))}
          </div>

          {documentsQuery.isError && (
            <p className="mt-6 text-red-600">{getErrorMessage(documentsQuery.error)}</p>
          )}

          {documentsQuery.isSuccess && (
            <SmartDocumentsTable
              documents={documentsQuery.data}
              loading={documentsQuery.isLoading}
              filters={filters}
              onFiltersChange={handleFiltersChange}
              columnVisibility={columnVisibility}
              onColumnVisibilityChange={handleColumnsChange}
              selectedId={selectedRowId}
              onSelect={setSelectedRowId}
              onOpen={(id) => navigate(`/saby/documents/${encodeURIComponent(id)}`)}
            />
          )}
        </div>
      )}
    </section>
  )
}

// Кликабельная плашка типа документа.
function TypeChip({
  label,
  count,
  active,
  onClick,
}: {
  label: string
  count: number
  active: boolean
  onClick: () => void
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`rounded-full px-3 py-1 text-sm transition-colors ${
        active
          ? 'bg-blue-600 font-medium text-white'
          : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
      }`}
    >
      {label} ({count})
    </button>
  )
}
