import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useDropzone } from 'react-dropzone'
import { getErrorMessage } from '../api/client'
import {
  formatConfidence,
  formatUploadedAt,
  getConfidenceClass,
  getDealStatusClass,
  getDealStatusLabel,
  type DocumentItem,
  type ExtractedField,
} from '../api/types'
import {
  deleteDocument,
  downloadChecklistCsv,
  getChecklist,
  getDeal,
  getDocumentText,
  getDocuments,
  openDocumentFile,
  updateDeal,
  uploadDocuments,
} from '../api/deals'

// Пока бэкенд не извлекает поля, вкладка работает с пустым набором.
const EMPTY_FIELDS: ExtractedField[] = []

// Заготовка вкладки с таблицей извлечённых полей.
function FieldsTab({ fields }: { fields: ExtractedField[] }) {
  return (
    <div>
      <h2 className="text-lg font-semibold">Поля сделки</h2>
      <div className="mt-3 overflow-x-auto">
        <table className="min-w-full border-collapse text-left text-sm">
          <thead>
            <tr className="border-b border-slate-200 text-slate-600">
              <th className="px-3 py-2 font-medium">Поле</th>
              <th className="px-3 py-2 font-medium">Значение</th>
              <th className="px-3 py-2 font-medium">Confidence</th>
            </tr>
          </thead>
          <tbody>
            {fields.length === 0 ? (
              <tr>
                <td colSpan={3} className="px-3 py-4 text-center text-slate-600">
                  Поля появятся после распознавания документов
                </td>
              </tr>
            ) : (
              fields.map((field) => (
                <tr key={field.key} className="border-b border-slate-100 last:border-0">
                  <td className="px-3 py-2 font-medium">{field.label}</td>
                  <td className="px-3 py-2">{field.value ?? '—'}</td>
                  <td className="px-3 py-2">
                    {formatConfidence(field.confidence ?? null)}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  )
}

export default function DealDetail() {
  const { dealId } = useParams()
  const id = Number(dealId)
  const enabled = Number.isFinite(id) && id > 0
  const queryClient = useQueryClient()
  const [uploadError, setUploadError] = useState('')
  // Текст OCR, открытый в окне просмотра, и ошибка просмотра документа.
  const [ocrText, setOcrText] = useState<{ documentId: number; text: string } | null>(null)
  const [viewerError, setViewerError] = useState('')
  // Активная вкладка на странице сделки.
  const [activeTab, setActiveTab] = useState<'documents' | 'fields'>('documents')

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

  function refreshDealData(): void {
    queryClient.invalidateQueries({ queryKey: ['documents', id] })
    queryClient.invalidateQueries({ queryKey: ['checklist', id] })
  }

  const uploadMutation = useMutation({
    mutationFn: (files: File[]) => uploadDocuments(id, files),
    onSuccess: () => {
      refreshDealData()
      setUploadError('')
    },
    onError: (error: unknown) => setUploadError(getErrorMessage(error)),
  })

  const deleteDocMutation = useMutation({
    mutationFn: deleteDocument,
    onSuccess: refreshDealData,
  })

  // Удаление документа только после явного подтверждения пользователем.
  function handleDeleteDocument(document: DocumentItem): void {
    const confirmed = window.confirm(
      `Удалить документ «${document.filename}»? Действие необратимо.`,
    )
    if (confirmed) deleteDocMutation.mutate(document.id)
  }

  // Выгрузка чек-листа в CSV через браузерное скачивание.
  async function exportChecklist(): Promise<void> {
    setViewerError('')
    try {
      await downloadChecklistCsv(id)
    } catch (error) {
      setViewerError(getErrorMessage(error))
    }
  }

  // Просмотр исходника: файл качается с токеном и открывается во вкладке.
  async function showSource(documentId: number): Promise<void> {
    setViewerError('')
    try {
      await openDocumentFile(documentId)
    } catch (error) {
      setViewerError(getErrorMessage(error))
    }
  }

  // Просмотр распознанного текста в модальном окне.
  async function showOcrText(documentId: number): Promise<void> {
    setViewerError('')
    try {
      const data = await getDocumentText(documentId)
      setOcrText({ documentId, text: data.ocr_text })
    } catch (error) {
      setViewerError(getErrorMessage(error))
    }
  }

  const statusMutation = useMutation({
    mutationFn: () => updateDeal(id, { status: 'complete' }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['deal', id] })
      queryClient.invalidateQueries({ queryKey: ['deals'] })
    },
  })

  const { getRootProps, getInputProps, isDragActive } = useDropzone({
    accept: {
      'image/jpeg': ['.jpg', '.jpeg'],
      'image/png': ['.png'],
      'application/pdf': ['.pdf'],
    },
    onDrop: (files: File[]) => {
      if (files.length > 0) {
        uploadMutation.mutate(files)
      }
    },
  })

  if (!enabled) {
    return <p className="text-red-600">Неверный номер сделки.</p>
  }

  if (dealQuery.isLoading) {
    return <p className="text-slate-600">Загрузка сделки…</p>
  }

  if (dealQuery.isError) {
    return <p className="text-red-600">{getErrorMessage(dealQuery.error)}</p>
  }

  return (
    <section className="space-y-6">
      <div>
        <Link to="/deals" className="text-sm text-blue-600 hover:underline">
          ← К списку сделок
        </Link>
        <div className="mt-2 flex items-center justify-between gap-4">
          <h1 className="text-2xl font-semibold">{dealQuery.data?.title}</h1>
          <span className={getDealStatusClass(dealQuery.data?.status ?? 'open')}>
            {getDealStatusLabel(dealQuery.data?.status ?? 'open')}
          </span>
        </div>
        {dealQuery.data?.description && (
          <p className="mt-2 text-slate-600">{dealQuery.data.description}</p>
        )}
        {dealQuery.data?.status === 'open' && (
          <button
            type="button"
            onClick={() => statusMutation.mutate()}
            disabled={statusMutation.isPending}
            className="mt-3 rounded border border-slate-300 px-3 py-1 text-sm text-slate-700 disabled:opacity-50"
          >
            Отметить как комплектную
          </button>
        )}
      </div>

      <div className="rounded-lg border border-slate-200 bg-white p-6">
        <h2 className="text-lg font-semibold">Загрузка документов</h2>
        <div
          {...getRootProps()}
          className="mt-3 cursor-pointer rounded-lg border-2 border-dashed border-slate-300 p-8 text-center text-slate-600 hover:border-blue-500"
        >
          <input {...getInputProps()} />
          {isDragActive
            ? 'Отпустите файлы здесь'
            : 'Перетащите JPG, PNG или PDF сюда либо нажмите для выбора'}
        </div>
        {uploadMutation.isPending && (
          <p className="mt-2 text-sm text-slate-600">Распознаём документы…</p>
        )}
        {uploadError && <p className="mt-2 text-sm text-red-600">{uploadError}</p>}
      </div>

      <div className="rounded-lg border border-slate-200 bg-white p-6">
        <div className="flex items-center justify-between gap-4">
          <h2 className="text-lg font-semibold">Чек-лист комплектности</h2>
          <button
            type="button"
            onClick={() => void exportChecklist()}
            className="rounded border border-slate-300 px-3 py-1 text-sm text-slate-700 hover:bg-slate-50"
          >
            Экспорт в CSV
          </button>
        </div>
        {checklistQuery.isLoading && (
          <p className="mt-2 text-slate-600">Проверяем…</p>
        )}
        {checklistQuery.isError && (
          <p className="mt-2 text-red-600">
            {getErrorMessage(checklistQuery.error)}
          </p>
        )}
        {checklistQuery.data && (
          <ul className="mt-3 space-y-1">
            {checklistQuery.data.present.map((name) => (
              <li key={name}>✅ {name}</li>
            ))}
            {checklistQuery.data.missing.map((name) => (
              <li key={name}>❌ {name}</li>
            ))}
          </ul>
        )}
      </div>

      <div className="rounded-lg border border-slate-200 bg-white p-6">
        <div className="flex gap-2 border-b border-slate-200" role="tablist">
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'documents'}
            onClick={() => setActiveTab('documents')}
            className={`border-b-2 px-3 py-2 text-sm font-medium ${
              activeTab === 'documents'
                ? 'border-blue-600 text-blue-700'
                : 'border-transparent text-slate-600 hover:text-slate-900'
            }`}
          >
            Документы
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'fields'}
            onClick={() => setActiveTab('fields')}
            className={`border-b-2 px-3 py-2 text-sm font-medium ${
              activeTab === 'fields'
                ? 'border-blue-600 text-blue-700'
                : 'border-transparent text-slate-600 hover:text-slate-900'
            }`}
          >
            Поля
          </button>
        </div>
        {activeTab === 'fields' ? (
          <div className="pt-4">
            <FieldsTab fields={EMPTY_FIELDS} />
          </div>
        ) : (
          <div className="pt-4">
            <h2 className="text-lg font-semibold">Документы</h2>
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
                <th className="px-3 py-2 font-medium">Тип</th>
                <th className="px-3 py-2 font-medium">Confidence</th>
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
                  <td className="px-3 py-2 font-medium">{document.filename}</td>
                  <td className="px-3 py-2">
                    {document.doc_type ?? 'Не определен'}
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
                        onClick={() => void showSource(document.id)}
                        className="text-sm text-blue-600 hover:underline"
                      >
                        Открыть исходник
                      </button>
                      <button
                        type="button"
                        onClick={() => void showOcrText(document.id)}
                        className="text-sm text-blue-600 hover:underline"
                      >
                        Показать распознанный текст
                      </button>
                      <button
                        type="button"
                        onClick={() => handleDeleteDocument(document)}
                        className="text-sm text-red-600 hover:underline"
                      >
                        Удалить
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
          </div>
        )}
      </div>

      {viewerError && (
        <p className="rounded border border-red-200 bg-red-50 p-3 text-sm text-red-700">
          {viewerError}
        </p>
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
