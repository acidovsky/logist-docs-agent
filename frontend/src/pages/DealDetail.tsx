import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { getErrorMessage } from '../api/client'
import { getCurrentUser } from '../api/auth'
import { listAssignableUsers } from '../api/users'
import { listStatuses } from '../api/statuses'
import DealFieldsPanel from '../components/DealFieldsPanel'
import DocumentViewer from '../components/DocumentViewer'
import TransportDocumentsPanel from '../components/TransportDocumentsPanel'
import {
  FALLBACK_DOCUMENT_TYPES,
  formatConfidence,
  formatUploadedAt,
  getConfidenceClass,
  getDealStatusLabel,
  SECTION_TABS,
  type DocumentItem,
} from '../api/types'
import {
  deleteDeal,
  deleteDocument,
  downloadChecklistCsv,
  getChecklist,
  getDeal,
  getDocumentTypes,
  getDocuments,
  updateDeal,
  updateDocumentTab,
  updateDocumentType,
} from '../api/deals'

export default function DealDetail() {
  const { dealId } = useParams()
  const id = Number(dealId)
  const enabled = Number.isFinite(id) && id > 0
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [statusError, setStatusError] = useState('')
  // Распознанный текст, открытый в окне просмотра, и ошибка просмотра файла.
  const [ocrText, setOcrText] = useState<{ documentId: number; text: string } | null>(
    null,
  )
  const [viewerError, setViewerError] = useState('')
  const [viewerDocument, setViewerDocument] = useState<DocumentItem | null>(null)

  const dealQuery = useQuery({
    queryKey: ['deal', id],
    queryFn: () => getDeal(id),
    enabled,
  })
  const documentsQuery = useQuery({
    queryKey: ['documents', id],
    queryFn: () => getDocuments(id),
    enabled,
  })
  const checklistQuery = useQuery({
    queryKey: ['checklist', id],
    queryFn: () => getChecklist(id),
    enabled,
  })
  const userQuery = useQuery({
    queryKey: ['current-user'],
    queryFn: getCurrentUser,
    staleTime: 5 * 60 * 1000,
  })
  const statusesQuery = useQuery({
    queryKey: ['statuses'],
    queryFn: () => listStatuses(),
  })
  const assignableQuery = useQuery({
    queryKey: ['assignable-users'],
    queryFn: listAssignableUsers,
    enabled: dealQuery.data?.can_assign ?? false,
  })
  const documentTypesQuery = useQuery({
    queryKey: ['document-types'],
    queryFn: getDocumentTypes,
  })
  const documentTypes = documentTypesQuery.data?.length
    ? documentTypesQuery.data
    : FALLBACK_DOCUMENT_TYPES

  function refreshDealData(): void {
    queryClient.invalidateQueries({ queryKey: ['documents', id] })
    queryClient.invalidateQueries({ queryKey: ['checklist', id] })
    queryClient.invalidateQueries({ queryKey: ['deal', id] })
    queryClient.invalidateQueries({ queryKey: ['deals'] })
  }

  const deleteDocMutation = useMutation({
    mutationFn: deleteDocument,
    onSuccess: refreshDealData,
  })

  // Ручная смена типа: сервер запоминает источник и больше не перезаписывает его.
  const typeMutation = useMutation({
    mutationFn: ({
      documentId,
      docType,
    }: {
      documentId: number
      docType: string
    }) => updateDocumentType(documentId, docType),
    onSuccess: refreshDealData,
  })

  // Перенос документа в раздел применяется сразу при выборе, без кнопки.
  const tabMutation = useMutation({
    mutationFn: ({
      documentId,
      tab,
    }: {
      documentId: number
      tab: string
    }) => updateDocumentTab(documentId, tab),
    onSuccess: () => {
      refreshDealData()
      // Перенос заполняет поля раздела — обновляем и панель полей.
      queryClient.invalidateQueries({ queryKey: ['deal-fields', id] })
    },
  })

  // Удаление документа только после явного подтверждения пользователем.
  function handleDeleteDocument(document: DocumentItem): void {
    const confirmed = window.confirm(
      `Удалить документ «${document.filename}»? Действие необратимо.`,
    )
    if (confirmed) deleteDocMutation.mutate(document.id)
  }

  // Выгрузка чек-листа по полям сделки в CSV.
  async function exportChecklist(): Promise<void> {
    setViewerError('')
    try {
      await downloadChecklistCsv(id)
    } catch (error) {
      setViewerError(getErrorMessage(error))
    }
  }

  // Пустой OCR не требует запроса к API — показываем сообщение в строке.
  function showOcrText(document: DocumentItem): void {
    if (!document.ocr_text) return
    setViewerError('')
    setOcrText({ documentId: document.id, text: document.ocr_text })
  }

  const statusMutation = useMutation({
    mutationFn: (statusId: number) => updateDeal(id, { status_id: statusId }),
    onSuccess: () => {
      setStatusError('')
      queryClient.invalidateQueries({ queryKey: ['deal', id] })
      queryClient.invalidateQueries({ queryKey: ['deals'] })
    },
    onError: (error: unknown) => setStatusError(getErrorMessage(error)),
  })

  const assignMutation = useMutation({
    mutationFn: (userId: number | null) =>
      updateDeal(id, { assigned_to_id: userId }),
    onSuccess: () => {
      setStatusError('')
      queryClient.invalidateQueries({ queryKey: ['deal', id] })
      queryClient.invalidateQueries({ queryKey: ['deals'] })
    },
    onError: (error: unknown) => setStatusError(getErrorMessage(error)),
  })

  // Сценарий нужен только системе: он определяет набор запрашиваемых документов.
  const scenarioMutation = useMutation({
    mutationFn: (input: {
      carrier_type?: 'own' | 'hired' | 'mixed'
      has_expeditor?: boolean
      takes_ownership?: boolean
    }) => updateDeal(id, input),
    onSuccess: () => {
      setStatusError('')
      queryClient.invalidateQueries({ queryKey: ['deal', id] })
      queryClient.invalidateQueries({ queryKey: ['scenario', id] })
    },
    onError: (error: unknown) => setStatusError(getErrorMessage(error)),
  })

  // Удаление заказа доступно из карточки: у списка больше нет кнопки «Удалить».
  const deleteDealMutation = useMutation({
    mutationFn: () => deleteDeal(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['deals'] })
      navigate('/deals')
    },
    onError: (error: unknown) => setStatusError(getErrorMessage(error)),
  })

  function handleDeleteDeal(): void {
    if (!window.confirm('Удалить заказ и все его документы? Действие необратимо.')) {
      return
    }
    deleteDealMutation.mutate()
  }

  // Отметить комплектной можно только при заполнении всех ключевых полей.
  const missingSections = checklistQuery.data?.missing ?? []
  const canComplete = checklistQuery.data != null && missingSections.length === 0

  if (!enabled) {
    return <p className="text-red-600">Неверный номер заказа.</p>
  }

  if (dealQuery.isLoading) {
    return <p className="text-slate-600">Загрузка заказа…</p>
  }

  if (dealQuery.isError) {
    return <p className="text-red-600">{getErrorMessage(dealQuery.error)}</p>
  }

  // Права приходят с сервера: владелец, назначенный, admin или матрица.
  const deal = dealQuery.data
  const canEdit = deal?.can_edit ?? false
  const canAssign = deal?.can_assign ?? false
  const isOwner = deal?.is_owner ?? false
  const isAdmin = userQuery.data?.role === 'admin'
  const canDelete = isOwner || isAdmin
  const statuses = statusesQuery.data ?? []
  const assignableUsers = assignableQuery.data ?? []
  const statusColor = deal?.status_color || '#64748b'
  const statusName = deal?.status_name || getDealStatusLabel(deal?.status ?? 'open')

  return (
    <section className="space-y-6">
      <div>
        <Link to="/deals" className="text-sm text-blue-600 hover:underline">
          ← К списку заказов
        </Link>
        <div className="mt-2 flex items-center justify-between gap-4">
          <h1 className="text-2xl font-semibold">{deal?.title}</h1>
          <span
            className="inline-flex items-center gap-1.5 rounded-full border px-2 py-1 text-xs font-medium"
            style={{
              borderColor: statusColor,
              backgroundColor: `${statusColor}1a`,
              color: statusColor,
            }}
          >
            <span
              className="h-2 w-2 rounded-full"
              style={{ backgroundColor: statusColor }}
              aria-hidden="true"
            />
            {statusName}
          </span>
        </div>

        <div className="mt-3 flex flex-wrap items-end gap-4">
          <label className="flex flex-col gap-1 text-xs text-slate-600">
            Статус
            <select
              value={deal?.status_id ?? ''}
              disabled={!canEdit || statusMutation.isPending || statuses.length === 0}
              onChange={(event) =>
                statusMutation.mutate(Number(event.target.value))
              }
              className="rounded border border-slate-300 bg-white px-2 py-1 text-sm text-slate-900 disabled:cursor-not-allowed disabled:bg-slate-50"
            >
              {deal?.status_id == null && <option value="">—</option>}
              {statuses.map((status) => (
                <option
                  key={status.id}
                  value={status.id}
                  disabled={status.code === 'complete' && !canComplete}
                >
                  {status.name}
                </option>
              ))}
            </select>
          </label>

          {canAssign ? (
            <label className="flex flex-col gap-1 text-xs text-slate-600">
              Назначена
              <select
                value={deal?.assigned_to_id ?? ''}
                disabled={assignMutation.isPending}
                onChange={(event) =>
                  assignMutation.mutate(
                    event.target.value ? Number(event.target.value) : null,
                  )
                }
                className="rounded border border-slate-300 bg-white px-2 py-1 text-sm text-slate-900 disabled:cursor-not-allowed disabled:bg-slate-50"
              >
                <option value="">Не назначена</option>
                {assignableUsers.map((user) => (
                  <option key={user.id} value={user.id}>
                    {user.email}
                  </option>
                ))}
              </select>
            </label>
          ) : (
            <p className="text-xs text-slate-600">
              Назначена:{' '}
              <span className="font-medium text-slate-800">
                {deal?.assigned_to_email || 'не назначена'}
              </span>
            </p>
          )}

          {canEdit && (
            <button
              type="button"
              onClick={() => void exportChecklist()}
              className="rounded border border-slate-300 px-3 py-1 text-sm text-slate-700 hover:bg-slate-50"
            >
              Экспорт в CSV
            </button>
          )}
        </div>

        <details className="mt-3 rounded border border-slate-200 bg-white px-3 py-2">
          <summary className="cursor-pointer text-sm font-medium text-slate-700">
            Настройки перевозки
            <span className="ml-2 text-xs font-normal text-slate-500">
              свой/наёмный транспорт, экспедитор — влияет только на набор
              запрашиваемых документов
            </span>
          </summary>
          <div className="mt-2 flex flex-wrap items-end gap-4">
            <label className="flex flex-col gap-1 text-xs text-slate-600">
              Перевозка
              <select
                value={deal?.carrier_type ?? 'own'}
                disabled={!canEdit || scenarioMutation.isPending}
                onChange={(event) =>
                  scenarioMutation.mutate({
                    carrier_type: event.target.value as
                      | 'own'
                      | 'hired'
                      | 'mixed',
                  })
                }
                className="rounded border border-slate-300 bg-white px-2 py-1 text-sm text-slate-900 disabled:cursor-not-allowed disabled:bg-slate-50"
              >
                <option value="own">Свой транспорт</option>
                <option value="hired">Наёмный перевозчик</option>
                <option value="mixed">Смешанный</option>
              </select>
            </label>
            <label className="flex items-center gap-2 text-sm text-slate-700">
              <input
                type="checkbox"
                checked={deal?.has_expeditor ?? false}
                disabled={!canEdit || scenarioMutation.isPending}
                onChange={(event) =>
                  scenarioMutation.mutate({
                    has_expeditor: event.target.checked,
                  })
                }
              />
              Есть экспедитор (ПЭ и ЭР)
            </label>
            <label className="flex items-center gap-2 text-sm text-slate-700">
              <input
                type="checkbox"
                checked={deal?.takes_ownership ?? false}
                disabled={!canEdit || scenarioMutation.isPending}
                onChange={(event) =>
                  scenarioMutation.mutate({
                    takes_ownership: event.target.checked,
                  })
                }
              />
              Принимаем груз во владение
            </label>
          </div>
        </details>

        {canEdit && checklistQuery.data && !canComplete && (
          <p className="mt-1 text-xs text-slate-500">
            Не хватает заполненных разделов: {missingSections.join(', ')}
          </p>
        )}
        {statusError && (
          <p className="mt-1 text-sm text-red-600">{statusError}</p>
        )}
        {canDelete && (
          <div className="mt-3 flex justify-end">
            <button
              type="button"
              onClick={handleDeleteDeal}
              disabled={deleteDealMutation.isPending}
              className="rounded border border-red-200 px-3 py-1 text-sm text-red-600 hover:bg-red-50 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {deleteDealMutation.isPending ? 'Удаляем…' : 'Удалить заказ'}
            </button>
          </div>
        )}
        {!canEdit && (
          <p className="mt-3 text-sm text-slate-500">
            Заказ доступен только для просмотра.
          </p>
        )}
      </div>

      <div className="grid items-start gap-6 xl:grid-cols-[minmax(360px,5fr)_7fr]">
        {/* Главное рабочее место: документы слева, поля справа. */}
        <section className="rounded-lg border border-slate-200 bg-white p-4">
          <h2 className="text-lg font-semibold">
            Документы ({documentsQuery.data?.length ?? 0})
          </h2>
          <p className="mt-1 text-sm text-slate-600">
            Нажмите на файл, чтобы посмотреть скан. Тип и раздел меняются
            прямо в строке — поля справа подхватят изменения.
          </p>
        {documentsQuery.isLoading && (
          <p className="mt-2 text-slate-600">Загрузка…</p>
        )}
        {documentsQuery.data?.length === 0 && (
          <p className="mt-2 text-slate-600">Документов пока нет.</p>
        )}
        <div className="mt-3 overflow-x-auto">
          <table className="min-w-full border-collapse text-left text-sm">
            <thead>
              <tr className="border-b border-slate-200 text-slate-600">
                <th className="px-3 py-2 font-medium">Имя файла</th>
                <th className="px-3 py-2 font-medium">Раздел</th>
                <th className="px-3 py-2 font-medium">Тип</th>
                <th className="px-3 py-2 font-medium">Точно</th>
                <th className="px-3 py-2 font-medium">Дата загрузки</th>
                <th className="px-3 py-2 text-right font-medium">Действия</th>
              </tr>
            </thead>
            <tbody>
              {documentsQuery.data?.map((document) => (
                <tr
                  key={document.id}
                  className="border-b border-slate-100 last:border-0"
                >
                  <td className="px-3 py-2 font-medium">
                    <button
                      type="button"
                      onClick={() => setViewerDocument(document)}
                      className="text-left text-blue-700 hover:underline"
                      title="Посмотреть документ"
                    >
                      {document.filename}
                    </button>
                  </td>
                  <td className="px-3 py-2">
                    <select
                      aria-label={`Раздел документа ${document.filename}`}
                      value={document.tab_key ?? 'other'}
                      disabled={!canEdit || tabMutation.isPending}
                      onChange={(event) =>
                        tabMutation.mutate({
                          documentId: document.id,
                          tab: event.target.value,
                        })
                      }
                      title="Выберите раздел — документ переедет в него сразу"
                      className="rounded border border-slate-300 bg-white px-2 py-1 text-sm disabled:cursor-not-allowed disabled:bg-slate-50 disabled:text-slate-500"
                    >
                      <option value="other">Без раздела</option>
                      {SECTION_TABS.map((tab) => (
                        <option key={tab.key} value={tab.key}>
                          {tab.label}
                        </option>
                      ))}
                    </select>
                  </td>
                  <td className="px-3 py-2">
                    <select
                      aria-label={`Тип документа ${document.filename}`}
                      value={document.doc_type ?? 'Другое'}
                      disabled={!canEdit || typeMutation.isPending}
                      onChange={(event) =>
                        typeMutation.mutate({
                          documentId: document.id,
                          docType: event.target.value,
                        })
                      }
                      title={
                        document.doc_type_manual
                          ? 'Тип задан вручную — автоматика его не изменит'
                          : `Источник типа: ${document.doc_type_source ?? 'неизвестен'}`
                      }
                      className={`rounded border border-slate-300 bg-white px-2 py-1 text-sm ${
                        document.doc_type_manual ? 'font-medium text-blue-700' : ''
                      } disabled:cursor-not-allowed disabled:bg-slate-50 disabled:text-slate-500`}
                    >
                      {document.doc_type && !documentTypes.includes(document.doc_type) && (
                        <option value={document.doc_type}>{document.doc_type}</option>
                      )}
                      {documentTypes.map((docType) => (
                        <option key={docType} value={docType}>
                          {docType}
                        </option>
                      ))}
                    </select>
                  </td>
                  <td className="px-3 py-2">
                    <span className={getConfidenceClass(document.confidence)}>
                      {formatConfidence(document.confidence)}
                    </span>
                  </td>
                  <td className="px-3 py-2 text-slate-600">
                    {formatUploadedAt(document.uploaded_at)}
                  </td>
                  <td className="px-3 py-2">
                    <div className="flex flex-wrap items-center justify-end gap-3">
                      <button
                        type="button"
                        onClick={() => setViewerDocument(document)}
                        className="text-sm text-blue-600 hover:underline"
                      >
                        Просмотр
                      </button>
                      {document.ocr_text ? (
                        <button
                          type="button"
                          onClick={() => showOcrText(document)}
                          className="text-sm text-blue-600 hover:underline"
                        >
                          Показать распознанный текст
                        </button>
                      ) : (
                        <span className="text-xs font-medium text-red-600">
                          Текст не распознан
                        </span>
                      )}
                      {canEdit && (
                        <button
                          type="button"
                          onClick={() => handleDeleteDocument(document)}
                          className="text-sm text-red-600 hover:underline"
                        >
                          Удалить
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        </section>

        <DealFieldsPanel
          dealId={id}
          readOnly={!canEdit}
          documents={documentsQuery.data ?? []}
          onRefresh={refreshDealData}
        />
      </div>

      <TransportDocumentsPanel dealId={id} readOnly={!canEdit} />

      {typeMutation.isError && (
        <p className="rounded border border-red-200 bg-red-50 p-3 text-sm text-red-700">
          Не удалось изменить тип: {getErrorMessage(typeMutation.error)}
        </p>
      )}
      {tabMutation.isError && (
        <p className="rounded border border-red-200 bg-red-50 p-3 text-sm text-red-700">
          Не удалось изменить раздел: {getErrorMessage(tabMutation.error)}
        </p>
      )}
      {viewerError && (
        <p className="rounded border border-red-200 bg-red-50 p-3 text-sm text-red-700">
          {viewerError}
        </p>
      )}

      {viewerDocument && (
        <DocumentViewer
          document={viewerDocument}
          onClose={() => setViewerDocument(null)}
        />
      )}

      {ocrText && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <div className="max-h-[80vh] w-full max-w-2xl overflow-hidden rounded-lg bg-white p-5 shadow-xl">
            <div className="flex items-center justify-between gap-4">
              <h2 className="text-lg font-semibold">Распознанный текст</h2>
              <button
                type="button"
                onClick={() => setOcrText(null)}
                className="rounded border border-slate-300 px-3 py-1 text-sm text-slate-700 hover:bg-slate-50"
              >
                Закрыть
              </button>
            </div>
            <pre className="mt-3 max-h-[60vh] overflow-auto whitespace-pre-wrap rounded bg-slate-50 p-3 text-sm">
              {ocrText.text}
            </pre>
          </div>
        </div>
      )}
    </section>
  )
}
