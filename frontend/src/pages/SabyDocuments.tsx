import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { getErrorMessage } from '../api/client'
import { getSabyDocuments, getSabyTypes } from '../api/deals'
import type { SabyTypeSummary } from '../api/types'
import { SmartDocumentsTable } from '../components/smart-table/SmartDocumentsTable'
import {
  createEmptySabyFilters,
  type SabyTableFilters,
} from '../components/smart-table/tableFilters'

// Страница просмотра документов Saby, доступных компании.
export default function SabyDocuments() {
  const navigate = useNavigate()
  const [selectedType, setSelectedType] = useState<string>('')
  const [selectedRowId, setSelectedRowId] = useState<string | null>(null)
  const [filters, setFilters] = useState<SabyTableFilters>(() => createEmptySabyFilters())

  const typesQuery = useQuery({
    queryKey: ['saby-types'],
    queryFn: () => getSabyTypes(),
  })

  const documentsQuery = useQuery({
    queryKey: ['saby-documents', selectedType],
    queryFn: () => getSabyDocuments(selectedType ? { type: selectedType } : {}),
    enabled: typesQuery.isSuccess,
  })

  return (
    <section>
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">Документы Saby</h1>
          <p className="mt-1 text-sm text-slate-500">
            Документы, доступные вашей компании через API Saby (СБИС).
          </p>
        </div>
        <button
          type="button"
          onClick={() => {
            typesQuery.refetch()
            documentsQuery.refetch()
          }}
          className="rounded border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50"
        >
          Обновить
        </button>
      </div>

      {typesQuery.isLoading && <p className="mt-6 text-slate-600">Загрузка типов документов…</p>}
      {typesQuery.isError && (
        <p className="mt-6 text-red-600">{getErrorMessage(typesQuery.error)}</p>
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
              onFiltersChange={setFilters}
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
