import { useState } from 'react'
import { useQuery, type UseQueryResult } from '@tanstack/react-query'
import { getErrorMessage } from '../api/client'
import {
  getSabyDocumentDetail,
  getSabyDocuments,
  getSabyTypes,
  openSabyDocumentFile,
} from '../api/deals'
import type { SabyDocumentDetail, SabyTypeSummary } from '../api/types'

// Страница просмотра документов Saby, доступных компании.
export default function SabyDocuments() {
  const [selectedType, setSelectedType] = useState<string>('')
  const [detailId, setDetailId] = useState<string>('')

  const typesQuery = useQuery({
    queryKey: ['saby-types'],
    queryFn: () => getSabyTypes(),
  })

  const documentsQuery = useQuery({
    queryKey: ['saby-documents', selectedType],
    queryFn: () => getSabyDocuments(selectedType ? { type: selectedType } : {}),
    enabled: typesQuery.isSuccess,
  })

  const detailQuery = useQuery({
    queryKey: ['saby-document-detail', detailId],
    queryFn: () => getSabyDocumentDetail(detailId),
    enabled: Boolean(detailId),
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
                setDetailId('')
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
                  setDetailId('')
                }}
              />
            ))}
          </div>

          {documentsQuery.isLoading && (
            <p className="mt-6 text-slate-600">Загрузка документов…</p>
          )}
          {documentsQuery.isError && (
            <p className="mt-6 text-red-600">{getErrorMessage(documentsQuery.error)}</p>
          )}

          {documentsQuery.isSuccess && (
            <div className="mt-6 overflow-hidden rounded-lg border border-slate-200 bg-white">
              {documentsQuery.data.length === 0 ? (
                <p className="p-6 text-slate-600">Документов за период нет.</p>
              ) : (
                <table className="w-full text-left text-sm">
                  <thead className="bg-slate-50 text-xs uppercase text-slate-500">
                    <tr>
                      <th className="px-4 py-2">Тип</th>
                      <th className="px-4 py-2">№</th>
                      <th className="px-4 py-2">Дата</th>
                      <th className="px-4 py-2">Состояние</th>
                      <th className="px-4 py-2">Контрагент</th>
                      <th className="px-4 py-2" />
                    </tr>
                  </thead>
                  <tbody>
                    {documentsQuery.data.map((doc) => (
                      <tr key={doc.id} className="border-t border-slate-100">
                        <td className="px-4 py-2 text-slate-600">{doc.type_name}</td>
                        <td className="px-4 py-2 font-medium">{doc.number || '—'}</td>
                        <td className="px-4 py-2">{doc.date || '—'}</td>
                        <td className="px-4 py-2">{doc.state || '—'}</td>
                        <td className="px-4 py-2">
                          {doc.party_name || '—'}
                          {doc.party_inn ? ` (ИНН ${doc.party_inn})` : ''}
                        </td>
                        <td className="px-4 py-2 text-right">
                          <button
                            type="button"
                            onClick={() =>
                              setDetailId(detailId === doc.id ? '' : doc.id)
                            }
                            className="text-blue-600 hover:underline"
                          >
                            {detailId === doc.id ? 'Скрыть' : 'Открыть'}
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          )}
        </div>
      )}

      {detailId && (
        <DocumentDetail
          detailId={detailId}
          query={detailQuery}
          onClose={() => setDetailId('')}
        />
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

// Панель с карточкой документа Saby.
function DocumentDetail({
  detailId,
  query,
  onClose,
}: {
  detailId: string
  query: UseQueryResult<SabyDocumentDetail, Error>
  onClose: () => void
}) {
  const [showRaw, setShowRaw] = useState(false)

  return (
    <div className="mt-6 rounded-lg border border-slate-200 bg-white p-6">
      <div className="flex items-start justify-between">
        <h2 className="text-lg font-semibold">Карточка документа</h2>
        <button
          type="button"
          onClick={onClose}
          className="text-sm text-slate-500 hover:text-slate-800"
        >
          Закрыть
        </button>
      </div>

      {query.isLoading && <p className="mt-4 text-slate-600">Загрузка карточки…</p>}
      {query.isError && (
        <p className="mt-4 text-red-600">{getErrorMessage(query.error)}</p>
      )}

      {query.isSuccess && (
        <dl className="mt-4 grid gap-2 text-sm sm:grid-cols-2">
          <DetailRow label="Тип" value={query.data.type_name} />
          <DetailRow label="Номер" value={query.data.number} />
          <DetailRow label="Дата" value={query.data.date} />
          <DetailRow label="Состояние" value={query.data.state} />
          <DetailRow label="Название" value={query.data.name} />
          <DetailRow
            label="Контрагент"
            value={
              query.data.party_name +
              (query.data.party_inn ? ` (ИНН ${query.data.party_inn})` : '')
            }
          />
        </dl>
      )}

      {query.isSuccess && (query.data.pdf_url || query.data.archive_url) && (
        <div className="mt-4 flex flex-wrap gap-3">
          {query.data.pdf_url && (
            <button
              type="button"
              onClick={() => openSabyDocumentFile(detailId, 'pdf')}
              className="rounded bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700"
            >
              Скачать PDF
            </button>
          )}
          {query.data.archive_url && (
            <button
              type="button"
              onClick={() => openSabyDocumentFile(detailId, 'archive')}
              className="rounded border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50"
            >
              Скачать архив (XML)
            </button>
          )}
        </div>
      )}

      {query.isSuccess && (
        <div className="mt-4">
          <button
            type="button"
            onClick={() => setShowRaw(!showRaw)}
            className="text-sm text-slate-500 hover:text-slate-800"
          >
            {showRaw ? 'Скрыть исходные данные' : 'Показать исходные данные (JSON)'}
          </button>
          {showRaw && (
            <pre className="mt-2 max-h-96 overflow-auto rounded bg-slate-50 p-4 text-xs text-slate-700">
              {JSON.stringify(query.data.raw, null, 2)}
            </pre>
          )}
        </div>
      )}
    </div>
  )
}

// Одна пара «название — значение» в карточке.
function DetailRow({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-xs uppercase text-slate-400">{label}</dt>
      <dd className="text-slate-800">{value || '—'}</dd>
    </div>
  )
}
