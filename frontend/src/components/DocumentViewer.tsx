import { useEffect, useState } from 'react'
import { getDocumentFileUrl, openDocumentFile } from '../api/deals'
import { getErrorMessage } from '../api/client'
import type { DocumentItem } from '../api/types'

interface DocumentViewerProps {
  document: DocumentItem
  onClose: () => void
}

function isPdf(document: DocumentItem): boolean {
  return document.filename.toLowerCase().endsWith('.pdf')
}

function isImage(document: DocumentItem): boolean {
  return /\.(png|jpe?g|bmp|tif|tiff|webp)$/i.test(document.filename)
}

// Встроенный просмотрщик исходного файла: PDF — iframe, изображение — img.
export default function DocumentViewer({ document, onClose }: DocumentViewerProps) {
  const [url, setUrl] = useState('')
  const [error, setError] = useState('')

  useEffect(() => {
    let cancelled = false
    let objectUrl = ''
    getDocumentFileUrl(document.id)
      .then((value) => {
        objectUrl = value
        if (!cancelled) setUrl(value)
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(getErrorMessage(err))
      })
    return () => {
      cancelled = true
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [document.id])

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
      <div className="flex max-h-[90vh] w-full max-w-4xl flex-col overflow-hidden rounded-lg bg-white p-5 shadow-xl">
        <div className="flex items-center justify-between gap-4">
          <div className="min-w-0">
            <h2 className="truncate text-lg font-semibold">{document.filename}</h2>
            <p className="text-xs text-slate-500">
              {document.doc_type ?? 'Другое'} · {document.tab_label}
            </p>
          </div>
          <div className="flex shrink-0 gap-2">
            <button
              type="button"
              onClick={() => void openDocumentFile(document.id)}
              className="rounded border border-slate-300 px-3 py-1 text-sm text-slate-700 hover:bg-slate-50"
            >
              Открыть в новой вкладке
            </button>
            <button
              type="button"
              onClick={onClose}
              className="rounded border border-slate-300 px-3 py-1 text-sm text-slate-700 hover:bg-slate-50"
            >
              Закрыть
            </button>
          </div>
        </div>

        <div className="mt-4 min-h-[50vh] flex-1 overflow-auto rounded bg-slate-50 p-2">
          {error ? (
            <p className="p-4 text-sm text-red-600">{error}</p>
          ) : !url ? (
            <p className="p-4 text-sm text-slate-600">Загрузка файла…</p>
          ) : isPdf(document) ? (
            <iframe
              title={document.filename}
              src={url}
              className="h-[70vh] w-full rounded bg-white"
            />
          ) : isImage(document) ? (
            <img
              src={url}
              alt={document.filename}
              className="mx-auto max-h-[70vh] rounded bg-white object-contain"
            />
          ) : (
            <p className="p-4 text-sm text-slate-600">
              Этот формат нельзя показать прямо здесь. Нажмите «Открыть в новой
              вкладке» выше.
            </p>
          )}
        </div>
      </div>
    </div>
  )
}
