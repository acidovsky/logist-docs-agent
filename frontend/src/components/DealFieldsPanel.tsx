import { Fragment, useEffect, useState } from 'react'
import { useDropzone } from 'react-dropzone'
import { useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { getErrorMessage } from '../api/client'
import {
  addFieldRow,
  deleteFieldRow,
  getDealFields,
  getDocumentTypes,
  getSabyCounterparties,
  importSabyCounterparties,
  updateDealField,
  updateDocumentTab,
  updateDocumentType,
  uploadDocuments,
  type FieldValueInput,
} from '../api/deals'
import {
  DOCUMENT_TYPE_TABS,
  FALLBACK_DOCUMENT_TYPES,
  formatConfidence,
  formatUploadedAt,
  SECTION_TABS,
  type DocumentItem,
  type FieldRow,
  type FieldValue,
  type SabyCounterparty,
} from '../api/types'

const OTHER_TAB_KEY = 'other'
const OTHER_TAB_LABEL = 'Другое'

// Ключ черновика значения в локальном состоянии компонента.
function draftKey(rowId: string, fieldKey: string): string {
  return `${rowId}::${fieldKey}`
}

// В записи есть данные, если заполнено хотя бы одно поле, кроме системного ID.
function rowHasValues(row: FieldRow): boolean {
  return row.values.some(
    (field) =>
      field.source !== 'system' && (field.value ?? '').trim().length > 0,
  )
}

// Подзаголовок для документов водителя: паспорт и водительское удостоверение.
function driverGroup(tabKey: string, fieldKey: string): string | null {
  if (tabKey !== 'drivers') return null
  if (fieldKey === 'паспорт_серия_номер') return 'Паспорт'
  if (
    fieldKey === 'ву_серия_номер' ||
    fieldKey === 'дата_выдачи_ву'
  ) {
    return 'Водительское удостоверение'
  }
  return null
}

// Подпись источника значения рядом с названием поля.
function SourceBadge({ field }: { field: FieldValue }) {
  if (field.source === 'ocr') {
    return (
      <span className="rounded bg-green-50 px-1.5 py-0.5 text-[10px] font-normal text-green-700">
        OCR {formatConfidence(field.confidence)}
      </span>
    )
  }
  if (field.source === 'manual') {
    return (
      <span className="rounded bg-blue-50 px-1.5 py-0.5 text-[10px] font-normal text-blue-700">
        Вручную
      </span>
    )
  }
  if (field.source === 'saby') {
    return (
      <span className="rounded bg-indigo-50 px-1.5 py-0.5 text-[10px] font-normal text-indigo-700">
        Saby
      </span>
    )
  }
  return null
}

interface DealFieldsPanelProps {
  dealId: number
  readOnly?: boolean
  documents?: DocumentItem[]
  // Список типов передаётся карточкой, чтобы не запрашивать его повторно.
  documentTypes?: string[]
  onRefresh?: () => void
  onOpenDocument?: (documentId: number) => void
  onShowOcr?: (document: DocumentItem) => void
  onDeleteDocument?: (document: DocumentItem) => void
}

// Панель полей сделки с вкладками по листам исходной таблицы ODS.
// Загрузка документов выполняется внутри выбранного раздела.
export default function DealFieldsPanel({
  dealId,
  readOnly = false,
  documents = [],
  documentTypes,
  onRefresh,
  onOpenDocument,
  onShowOcr,
  onDeleteDocument,
}: DealFieldsPanelProps) {
  const queryClient = useQueryClient()
  const fieldsQuery = useQuery({
    queryKey: ['deal-fields', dealId],
    queryFn: () => getDealFields(dealId),
  })
  // Вкладка хранится в адресе, чтобы из списка сделок можно было открыть нужный раздел.
  const [searchParams, setSearchParams] = useSearchParams()
  const requestedTab = searchParams.get('tab')
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const [error, setError] = useState('')
  // Черновики типа и раздела для каждого документа (ручная разметка).
  const [documentDrafts, setDocumentDrafts] = useState<
    Record<number, { docType: string; tab: string }>
  >({})
  const [documentError, setDocumentError] = useState('')

  // При получении данных сервера обновляем черновики введённых значений.
  useEffect(() => {
    if (!fieldsQuery.data) return
    const next: Record<string, string> = {}
    fieldsQuery.data.tabs.forEach((tab) => {
      tab.rows.forEach((row) => {
        row.values.forEach((field) => {
          next[draftKey(row.id, field.key)] = field.value ?? ''
        })
      })
    })
    setDrafts(next)
  }, [fieldsQuery.data])

  // Типы документов нужны для ручного выбора; карточка обычно передаёт их.
  const documentTypesQuery = useQuery({
    queryKey: ['document-types'],
    queryFn: getDocumentTypes,
    enabled: documentTypes === undefined,
  })
  const availableDocumentTypes =
    documentTypes?.length
      ? documentTypes
      : documentTypesQuery.data?.length
        ? documentTypesQuery.data
        : FALLBACK_DOCUMENT_TYPES

  // Подставляем текущие тип и раздел документа в черновики.
  useEffect(() => {
    setDocumentDrafts((previous) => {
      const next = { ...previous }
      for (const document of documents) {
        if (next[document.id]) continue
        next[document.id] = {
          docType: document.doc_type ?? 'Другое',
          tab: document.tab_key ?? OTHER_TAB_KEY,
        }
      }
      return next
    })
  }, [documents])

  function applyFields(data: Awaited<ReturnType<typeof getDealFields>>): void {
    queryClient.setQueryData(['deal-fields', dealId], data)
    setError('')
  }

  const patchMutation = useMutation({
    mutationFn: (input: FieldValueInput) => updateDealField(dealId, input),
    onSuccess: applyFields,
    onError: (mutationError: unknown) => setError(getErrorMessage(mutationError)),
  })
  const addRowMutation = useMutation({
    mutationFn: (tab: string) => addFieldRow(dealId, tab),
    onSuccess: applyFields,
    onError: (mutationError: unknown) => setError(getErrorMessage(mutationError)),
  })
  const deleteRowMutation = useMutation({
    mutationFn: (input: { tab: string; rowId: string }) =>
      deleteFieldRow(dealId, input.tab, input.rowId),
    onSuccess: applyFields,
    onError: (mutationError: unknown) => setError(getErrorMessage(mutationError)),
  })
  const uploadMutation = useMutation({
    mutationFn: (input: { tab: string; files: File[] }) =>
      uploadDocuments(dealId, input.files, input.tab),
    onSuccess: () => {
      setError('')
      // Новые документы могут заполнить поля выбранного раздела.
      queryClient.invalidateQueries({ queryKey: ['deal-fields', dealId] })
      onRefresh?.()
    },
    onError: (mutationError: unknown) => setError(getErrorMessage(mutationError)),
  })

  // Ручная разметка документа: сначала тип, затем перенос в раздел.
  const documentMutation = useMutation({
    mutationFn: async (input: {
      document: DocumentItem
      docType: string
      tab: string
    }): Promise<void> => {
      const currentType = input.document.doc_type ?? 'Другое'
      const currentTab = input.document.tab_key ?? OTHER_TAB_KEY
      if (input.docType !== currentType) {
        await updateDocumentType(input.document.id, input.docType)
      }
      if (input.tab !== currentTab) {
        await updateDocumentTab(input.document.id, input.tab)
      }
    },
    onSuccess: () => {
      setDocumentError('')
      queryClient.invalidateQueries({ queryKey: ['deal-fields', dealId] })
      queryClient.invalidateQueries({ queryKey: ['documents', dealId] })
      queryClient.invalidateQueries({ queryKey: ['deals'] })
      onRefresh?.()
    },
    onError: (mutationError: unknown) =>
      setDocumentError(getErrorMessage(mutationError)),
  })

  // При смене типа предлагаем очевидный раздел, но оставляем ручной выбор.
  function changeDocumentType(documentId: number, docType: string): void {
    setDocumentDrafts((previous) => {
      const current = previous[documentId] ?? {
        docType,
        tab: OTHER_TAB_KEY,
      }
      return {
        ...previous,
        [documentId]: {
          docType,
          tab: DOCUMENT_TYPE_TABS[docType] ?? current.tab,
        },
      }
    })
  }

  function changeDocumentTab(documentId: number, tab: string): void {
    setDocumentDrafts((previous) => ({
      ...previous,
      [documentId]: {
        docType: previous[documentId]?.docType ?? 'Другое',
        tab,
      },
    }))
  }

  // Выбор контрагентов из входящих документов Saby.
  const [sabyOpen, setSabyOpen] = useState(false)
  const [sabySearch, setSabySearch] = useState('')
  const [selectedInns, setSelectedInns] = useState<string[]>([])
  const sabyQuery = useQuery({
    queryKey: ['saby-counterparties'],
    queryFn: () => getSabyCounterparties(),
    enabled: sabyOpen,
  })
  const sabyMutation = useMutation({
    mutationFn: (inns: string[]) => importSabyCounterparties(dealId, { inns }),
    onSuccess: (data) => {
      applyFields(data)
      setSabyOpen(false)
      setSelectedInns([])
      queryClient.invalidateQueries({ queryKey: ['deals'] })
    },
    onError: (mutationError: unknown) => setError(getErrorMessage(mutationError)),
  })

  const { getRootProps, getInputProps, isDragActive } = useDropzone({
    accept: {
      'image/jpeg': ['.jpg', '.jpeg'],
      'image/png': ['.png'],
      'application/pdf': ['.pdf'],
    },
    onDrop: (files: File[]) => {
      const tab = requestedTab ?? fieldsQuery.data?.tabs[0]?.key ?? OTHER_TAB_KEY
      if (files.length > 0 && !readOnly) {
        uploadMutation.mutate({ tab, files })
      }
    },
  })

  if (fieldsQuery.isLoading) {
    return (
      <div className="rounded-lg border border-slate-200 bg-white p-6">
        <p className="text-slate-600">Загрузка полей…</p>
      </div>
    )
  }

  if (fieldsQuery.isError) {
    return (
      <div className="rounded-lg border border-slate-200 bg-white p-6">
        <p className="text-red-600">{getErrorMessage(fieldsQuery.error)}</p>
      </div>
    )
  }

  const tabs = [
    ...(fieldsQuery.data?.tabs ?? []),
    { key: OTHER_TAB_KEY, label: OTHER_TAB_LABEL, rows: [] },
  ]
  const currentTab = tabs.find((tab) => tab.key === requestedTab) ?? tabs[0]
  if (!currentTab) return null

  // Переключение вкладки обновляет адрес, не добавляя запись в историю.
  function selectTab(key: string): void {
    const next = new URLSearchParams(searchParams)
    next.set('tab', key)
    setSearchParams(next, { replace: true })
  }

  const currentDocuments = documents.filter((document) =>
    currentTab.key === OTHER_TAB_KEY
      ? !document.tab_key
      : document.tab_key === currentTab.key,
  )
  const otherDocumentsCount = documents.filter(
    (document) => !document.tab_key,
  ).length

  // Сохраняем поле по blur, если значение действительно изменилось.
  function commitField(rowId: string, field: FieldValue): void {
    const inputId = draftKey(rowId, field.key)
    const nextValue = (drafts[inputId] ?? '').trim()
    const currentValue = (field.value ?? '').trim()
    if (nextValue === currentValue) return
    patchMutation.mutate({
      tab: currentTab.key,
      row_id: rowId,
      field_key: field.key,
      value: nextValue || null,
    })
  }

  function handleDeleteRow(rowId: string, index: number): void {
    if (!window.confirm(`Удалить запись ${index + 1} из вкладки «${currentTab.label}»?`)) {
      return
    }
    deleteRowMutation.mutate({ tab: currentTab.key, rowId })
  }

  return (
    <div className="rounded-lg border border-slate-200 bg-white p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold">Поля сделки</h2>
          <p className="mt-1 text-sm text-slate-600">
            {readOnly
              ? 'Чужая сделка доступна только для просмотра — поля нельзя редактировать.'
              : 'Документы загружаются внутри выбранного раздела. Любое поле можно поправить вручную — после потери фокуса изменение сохранится.'}
          </p>
        </div>
      </div>

      <div className="mt-4 flex flex-wrap gap-1.5" role="tablist">
        {tabs.map((tab) => {
          const selected = tab.key === currentTab.key
          const isOther = tab.key === OTHER_TAB_KEY
          const count = isOther
            ? otherDocumentsCount
            : tab.rows.filter(rowHasValues).length
          const filled = count > 0
          // Цвет вкладки рассказывает о заполненности: зелёный — есть данные,
          // серый — пусто, красный — документы без раздела. Выбранная вкладка
          // не перекрашивается в синий, а становится светлее и получает рамку
          // в своём же цвете.
          const idleColorClass = filled
            ? isOther
              ? 'border-red-200 bg-red-100 text-red-700 hover:bg-red-200'
              : 'border-green-200 bg-green-100 text-green-800 hover:bg-green-200'
            : 'border-slate-200 bg-slate-100 text-slate-600 hover:bg-slate-200'
          const selectedColorClass = filled
            ? isOther
              ? 'border-red-400 bg-red-50 text-red-800 ring-2 ring-red-300'
              : 'border-green-400 bg-green-50 text-green-900 ring-2 ring-green-300'
            : 'border-slate-400 bg-slate-50 text-slate-700 ring-2 ring-slate-300'
          return (
            <button
              key={tab.key}
              type="button"
              role="tab"
              aria-selected={selected}
              onClick={() => selectTab(tab.key)}
              title={
                isOther
                  ? `Документов без раздела: ${count}`
                  : `Записей в разделе «${tab.label}»: ${count}`
              }
              className={`whitespace-nowrap rounded border px-2.5 py-1 text-sm transition-colors ${
                selected
                  ? `font-semibold shadow-sm ${selectedColorClass}`
                  : `font-medium ${idleColorClass}`
              }`}
            >
              {tab.label} ({count})
            </button>
          )
        })}
      </div>

      <div className="mt-4 space-y-4" role="tabpanel">
        {!readOnly && (
          <div
            {...getRootProps()}
            className="cursor-pointer rounded-lg border-2 border-dashed border-slate-300 p-4 text-center text-slate-600 hover:border-blue-500"
          >
            <input {...getInputProps()} />
            <p className="text-sm font-medium">
              Загрузить документы в раздел «{currentTab.label}»
            </p>
            <p className="mt-1 text-xs">
              {isDragActive
                ? 'Отпустите файлы здесь'
                : 'JPG, PNG или PDF — перетащите сюда либо нажмите для выбора'}
            </p>
            {uploadMutation.isPending && (
              <p className="mt-2 text-sm text-blue-700">Распознаём документы…</p>
            )}
          </div>
        )}

        {currentTab.key === OTHER_TAB_KEY && (
          <div className="rounded-lg border border-slate-200 p-4">
            <h3 className="text-sm font-semibold text-slate-700">
              Разметка документов
            </h3>
            <p className="mt-1 text-sm text-slate-600">
              Выберите тип и раздел — документ переедет в нужную вкладку.
              Раздел подставляется по типу, но его можно изменить.
            </p>
            {currentDocuments.length === 0 && (
              <p className="mt-3 text-sm text-slate-500">
                В «Другое» нет документов.
              </p>
            )}
            <ul className="mt-3 space-y-3">
              {currentDocuments.map((document) => {
                const draft = documentDrafts[document.id] ?? {
                  docType: document.doc_type ?? 'Другое',
                  tab: document.tab_key ?? OTHER_TAB_KEY,
                }
                return (
                  <li
                    key={document.id}
                    className="rounded border border-slate-100 bg-slate-50 p-3 text-sm"
                  >
                    <p className="font-medium">{document.filename}</p>
                    <div className="mt-2 flex flex-wrap items-end gap-2">
                      <label className="block">
                        <span className="text-xs font-medium text-slate-600">
                          Тип
                        </span>
                        <select
                          value={draft.docType}
                          onChange={(event) =>
                            changeDocumentType(document.id, event.target.value)
                          }
                          disabled={readOnly}
                          className="mt-1 block rounded border border-slate-300 bg-white px-2 py-1 text-sm disabled:bg-slate-100"
                        >
                          {availableDocumentTypes.map((type) => (
                            <option key={type} value={type}>
                              {type}
                            </option>
                          ))}
                          {!availableDocumentTypes.includes('Другое') && (
                            <option value="Другое">Другое</option>
                          )}
                          {!availableDocumentTypes.includes(draft.docType) &&
                            draft.docType !== 'Другое' && (
                              <option value={draft.docType}>{draft.docType}</option>
                            )}
                        </select>
                      </label>
                      <label className="block">
                        <span className="text-xs font-medium text-slate-600">
                          Раздел
                        </span>
                        <select
                          value={draft.tab}
                          onChange={(event) =>
                            changeDocumentTab(document.id, event.target.value)
                          }
                          disabled={readOnly}
                          className="mt-1 block rounded border border-slate-300 bg-white px-2 py-1 text-sm disabled:bg-slate-100"
                        >
                          {SECTION_TABS.map((tab) => (
                            <option key={tab.key} value={tab.key}>
                              {tab.label}
                            </option>
                          ))}
                          <option value={OTHER_TAB_KEY}>{OTHER_TAB_LABEL}</option>
                        </select>
                      </label>
                      {!readOnly && (
                        <button
                          type="button"
                          onClick={() =>
                            documentMutation.mutate({
                              document,
                              docType: draft.docType,
                              tab: draft.tab,
                            })
                          }
                          disabled={
                            documentMutation.isPending ||
                            draft.tab === OTHER_TAB_KEY
                          }
                          className="rounded bg-blue-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50"
                        >
                          Применить
                        </button>
                      )}
                    </div>
                  </li>
                )
              })}
            </ul>
            {documentError && (
              <p className="mt-2 text-sm text-red-600">{documentError}</p>
            )}
          </div>
        )}

        {currentTab.rows.map((row, rowIndex) => {
          const visibleFields = row.values.filter(
            (field) => field.source !== 'system',
          )
          return (
          <div key={row.id} className="rounded-lg border border-slate-200 p-4">
            <div className="flex items-center justify-between gap-3">
              <h3 className="text-sm font-semibold text-slate-700">
                {currentTab.label}: запись {rowIndex + 1}
              </h3>
              {!readOnly && currentTab.rows.length > 1 && (
                <button
                  type="button"
                  onClick={() => handleDeleteRow(row.id, rowIndex)}
                  disabled={deleteRowMutation.isPending}
                  className="text-sm text-red-600 hover:underline disabled:opacity-50"
                >
                  Удалить запись
                </button>
              )}
            </div>

            <div className="mt-4 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
              {visibleFields.map((field, index) => {
                const inputId = draftKey(row.id, field.key)
                const group = driverGroup(currentTab.key, field.key)
                const firstInGroup =
                  group !== null &&
                  visibleFields.findIndex(
                    (item) => driverGroup(currentTab.key, item.key) === group,
                  ) === index
                return (
                  <Fragment key={field.key}>
                    {firstInGroup && (
                      <h4 className="col-span-full border-b border-slate-200 pb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">
                        {group}
                      </h4>
                    )}
                    <label className="block">
                      <span className="flex flex-wrap items-center gap-2 text-xs font-medium text-slate-600">
                        {field.label}
                        <SourceBadge field={field} />
                      </span>
                      <input
                        type="text"
                        value={drafts[inputId] ?? ''}
                        placeholder="—"
                        onChange={(event) =>
                          setDrafts((previous) => ({
                            ...previous,
                            [inputId]: event.target.value,
                          }))
                        }
                        onBlur={() => commitField(row.id, field)}
                        onKeyDown={(event) => {
                          if (event.key === 'Enter') event.currentTarget.blur()
                        }}
                        disabled={readOnly}
                        className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm disabled:bg-slate-50 disabled:text-slate-500"
                      />
                    </label>
                  </Fragment>
                )
              })}
            </div>
          </div>
          )
        })}

        {currentTab.key !== OTHER_TAB_KEY && !readOnly && (
          <div className="flex flex-wrap gap-2">
            {currentTab.key === 'counterparties' && (
              <button
                type="button"
                onClick={() => {
                  setSelectedInns([])
                  setSabyOpen(true)
                }}
                className="rounded bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-700"
              >
                Загрузить из Saby
              </button>
            )}
            <button
              type="button"
              onClick={() => addRowMutation.mutate(currentTab.key)}
              disabled={addRowMutation.isPending}
              className="rounded border border-slate-300 px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-50 disabled:opacity-50"
            >
              + Добавить запись
            </button>
          </div>
        )}

        {currentDocuments.length > 0 && (
          <div className="rounded-lg border border-slate-200 p-4">
            <h3 className="text-sm font-semibold text-slate-700">
              Документы раздела «{currentTab.label}»
            </h3>
            <ul className="mt-2 space-y-2">
              {currentDocuments.map((document) => (
                <li
                  key={document.id}
                  className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-2 text-sm last:border-0 last:pb-0"
                >
                  <span>
                    <span className="font-medium">{document.filename}</span>
                    <span className="ml-2 text-xs text-slate-500">
                      {document.doc_type ?? 'Не определен'} ·{' '}
                      {formatUploadedAt(document.uploaded_at)}
                    </span>
                  </span>
                  <span className="flex flex-wrap items-center gap-3">
                    {onOpenDocument && (
                      <button
                        type="button"
                        onClick={() => onOpenDocument(document.id)}
                        className="text-xs text-blue-600 hover:underline"
                      >
                        Открыть исходник
                      </button>
                    )}
                    {document.ocr_text ? (
                      onShowOcr && (
                        <button
                          type="button"
                          onClick={() => onShowOcr(document)}
                          className="text-xs text-blue-600 hover:underline"
                        >
                          Показать распознанный текст
                        </button>
                      )
                    ) : (
                      <span className="text-xs font-medium text-red-600">
                        Текст не распознан
                      </span>
                    )}
                    {!readOnly && onDeleteDocument && (
                      <button
                        type="button"
                        onClick={() => onDeleteDocument(document)}
                        className="text-xs text-red-600 hover:underline"
                      >
                        Удалить
                      </button>
                    )}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>

      {(error || patchMutation.isError) && (
        <p className="mt-3 text-sm text-red-600">
          {error || getErrorMessage(patchMutation.error)}
        </p>
      )}

      {sabyOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4">
          <div className="max-h-[90vh] w-full max-w-3xl overflow-auto rounded-lg bg-white p-6 shadow-xl">
            <div className="flex items-start justify-between gap-3">
              <div>
                <h2 className="text-lg font-semibold">
                  Контрагенты из входящих документов Saby
                </h2>
                <p className="mt-1 text-sm text-slate-600">
                  Выберите контрагентов — их реквизиты попадут в раздел
                  «Контрагенты» этой сделки. Вручную введённые поля не
                  перезаписываются.
                </p>
              </div>
              <button
                type="button"
                onClick={() => setSabyOpen(false)}
                className="text-2xl leading-none text-slate-400 hover:text-slate-700"
                aria-label="Закрыть"
              >
                ×
              </button>
            </div>

            <input
              type="text"
              value={sabySearch}
              onChange={(event) => setSabySearch(event.target.value)}
              placeholder="Поиск по названию или ИНН"
              className="mt-4 w-full rounded border border-slate-300 px-3 py-2 text-sm"
            />

            <div className="mt-3 max-h-96 space-y-1 overflow-auto rounded border border-slate-200 p-2">
              {sabyQuery.isLoading && (
                <p className="p-2 text-sm text-slate-600">Загружаем из Saby…</p>
              )}
              {sabyQuery.isError && (
                <p className="p-2 text-sm text-red-600">
                  {getErrorMessage(sabyQuery.error)}
                </p>
              )}
              {sabyQuery.data
                ?.filter((party: SabyCounterparty) => {
                  const needle = sabySearch.trim().toLowerCase()
                  if (!needle) return true
                  return [party.name, party.full_name, party.inn]
                    .join(' ')
                    .toLowerCase()
                    .includes(needle)
                })
                .map((party: SabyCounterparty) => {
                  const checked = selectedInns.includes(party.inn)
                  return (
                    <label
                      key={`${party.inn}-${party.kpp}`}
                      className="flex cursor-pointer items-start gap-2 rounded p-2 text-sm hover:bg-slate-50"
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() =>
                          setSelectedInns((previous) =>
                            checked
                              ? previous.filter((inn) => inn !== party.inn)
                              : [...previous, party.inn],
                          )
                        }
                        className="mt-0.5"
                      />
                      <span className="flex-1">
                        <span className="font-medium">
                          {party.name || party.full_name}
                        </span>
                        <span className="ml-2 text-xs text-slate-500">
                          {party.inn}
                          {party.kpp ? ` / ${party.kpp}` : ''} · {party.kind}
                        </span>
                        <span className="block text-xs text-slate-500">
                          {party.documents_count} док. · последний{' '}
                          {party.last_document_date}
                        </span>
                      </span>
                    </label>
                  )
                })}
            </div>

            <div className="mt-4 flex flex-wrap justify-end gap-2">
              <button
                type="button"
                onClick={() => setSabyOpen(false)}
                className="rounded border border-slate-300 px-3 py-2 text-sm text-slate-700 hover:bg-slate-50"
              >
                Отмена
              </button>
              <button
                type="button"
                disabled={selectedInns.length === 0 || sabyMutation.isPending}
                onClick={() => sabyMutation.mutate(selectedInns)}
                className="rounded bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
              >
                Добавить выбранные ({selectedInns.length})
              </button>
            </div>
            {sabyQuery.data?.length === 0 && (
              <p className="mt-2 text-sm text-slate-500">
                Входящих документов за последний год не найдено.
              </p>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
