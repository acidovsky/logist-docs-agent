import { useEffect, useState } from 'react'
import { getDocumentFileUrl } from '../api/deals'
import {
  SECTION_TABS,
  formatConfidence,
  formatUploadedAt,
  type DocumentItem,
} from '../api/types'

// Боковая «ручка» рядом с зоной загрузки: правая половина единого блока
// той же высоты, что и сама зона (углы круглые только справа — стык острый).
// Цвет — приглушённый серый, почти без цвета. Клик — выезжает панель файлов.
export function FilesDrawerTab({
  count,
  onOpen,
}: {
  count?: number
  onOpen: () => void
}) {
  return (
    <button
      type="button"
      aria-label="Открыть загруженные файлы"
      title="Загруженные файлы заказа"
      onClick={(event) => {
        // Страховка на случай, если ручку когда-нибудь вернут внутрь зоны.
        event.stopPropagation()
        onOpen()
      }}
      className="flex w-10 shrink-0 flex-col items-center justify-center gap-1.5 self-stretch rounded-l-none rounded-r-xl border-2 border-slate-600 bg-slate-500 px-1 py-2 text-white shadow-sm transition-colors hover:bg-slate-600"
    >
      <span aria-hidden="true" className="text-base leading-none">
        ▤
      </span>
      <span
        className="text-[11px] font-semibold uppercase tracking-wide"
        style={{ writingMode: 'vertical-rl' }}
      >
        Файлы{count != null ? ` · ${count}` : ''}
      </span>
    </button>
  )
}

// Мини-превью на лету: картинка грузится из самого файла (blob-URL) и
// показывается маленькой превьюшкой; не-картинки — плитка с расширением.
function FileThumbnail({ document }: { document: DocumentItem }) {
  const [url, setUrl] = useState<string | null>(null)
  const isImage = /\.(jpe?g|png|webp|bmp)$/i.test(document.filename)

  useEffect(() => {
    if (!isImage) return
    let alive = true
    let createdUrl = ''
    getDocumentFileUrl(document.id)
      .then((objectUrl) => {
        if (alive) {
          createdUrl = objectUrl
          setUrl(objectUrl)
        } else {
          URL.revokeObjectURL(objectUrl)
        }
      })
      .catch(() => undefined)
    return () => {
      alive = false
      if (createdUrl) URL.revokeObjectURL(createdUrl)
    }
  }, [document.id, isImage])

  const extension =
    document.filename.split('.').pop()?.toUpperCase().slice(0, 4) || 'Файл'

  if (url) {
    return (
      <img
        src={url}
        alt={document.filename}
        className="h-16 w-20 shrink-0 rounded-lg border border-slate-200 bg-white object-cover"
      />
    )
  }
  return (
    <div
      aria-hidden="true"
      className="flex h-16 w-20 shrink-0 flex-col items-center justify-center gap-0.5 rounded-lg border border-slate-200 bg-white text-slate-500"
    >
      <span className="text-lg leading-none">▤</span>
      <span className="text-[10px] font-semibold uppercase">{extension}</span>
    </div>
  )
}

interface FilesDrawerProps {
  open: boolean
  onClose: () => void
  documents: DocumentItem[]
  // Фильтр по разделу: null — все файлы (общая зона), ключ раздела —
  // только документы этого раздела, 'other' — документы без раздела.
  tabFilter?: string | null
  canEdit?: boolean
  // Пока идёт смена раздела/типа — селекты в строках отключены.
  busy?: boolean
  documentTypes?: string[]
  onPreview: (document: DocumentItem) => void
  onShowText?: (document: DocumentItem) => void
  onDelete?: (document: DocumentItem) => void
  onTabChange?: (document: DocumentItem, tab: string) => void
  onTypeChange?: (document: DocumentItem, docType: string) => void
}

// Боковая панель справа: все загруженные файлы заказа одним списком,
// который можно листать до самого низа, не уходя со страницы заказа.
// Немодальная: основной интерфейс слева не затемняется и остаётся
// кликабельным — можно подглядывать в файлы и перепечатывать данные
// в поля, панель закрывается крестиком или повторным нажатием ручки.
// Строки: превью, раздел, тип, просмотр, распознанный текст и удаление.
export default function FilesDrawer({
  open,
  onClose,
  documents,
  tabFilter = null,
  canEdit = false,
  busy = false,
  documentTypes = [],
  onPreview,
  onShowText,
  onDelete,
  onTabChange,
  onTypeChange,
}: FilesDrawerProps) {
  if (!open) return null

  const visibleDocuments =
    tabFilter == null
      ? documents
      : documents.filter((document) =>
          tabFilter === 'other'
            ? !document.tab_key
            : document.tab_key === tabFilter,
        )
  const filterLabel =
    tabFilter == null
      ? null
      : tabFilter === 'other'
        ? 'Без раздела'
        : (SECTION_TABS.find((tab) => tab.key === tabFilter)?.label ??
          tabFilter)

  function preview(document: DocumentItem): void {
    onPreview(document)
    onClose()
  }

  return (
    <div
      className="pointer-events-none fixed inset-0 z-50"
      role="complementary"
      aria-label="Загруженные файлы"
    >
      <aside className="pointer-events-auto absolute right-0 top-0 flex h-full w-[min(460px,94vw)] flex-col bg-white shadow-2xl">
        <div className="flex items-center justify-between gap-3 border-b border-slate-200 px-4 py-3">
          <h2 className="text-base font-semibold text-slate-900">
            {filterLabel
              ? `Файлы раздела «${filterLabel}» (${visibleDocuments.length})`
              : `Загруженные файлы (${visibleDocuments.length})`}
          </h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Закрыть загруженные файлы"
            className="flex h-9 w-9 items-center justify-center rounded-lg border border-slate-300 text-lg leading-none text-slate-700 hover:bg-slate-50"
          >
            ×
          </button>
        </div>
        <div className="flex-1 overflow-y-auto px-3 py-3">
          {visibleDocuments.length === 0 ? (
            <p className="text-sm text-slate-500">
              {filterLabel
                ? `В разделе «${filterLabel}» файлов пока нет — перетащите документы в зону этого раздела, и они появятся здесь.`
                : 'Файлов пока нет — перетащите документы в зону выше или в раздел полей, и они появятся здесь.'}
            </p>
          ) : (
            <ul className="space-y-2">
              {visibleDocuments.map((document) => (
                <li
                  key={document.id}
                  className="flex gap-3 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2"
                >
                  <button
                    type="button"
                    onClick={() => preview(document)}
                    title="Посмотреть документ"
                    className="shrink-0 self-start"
                  >
                    <FileThumbnail document={document} />
                  </button>
                  <div className="min-w-0 flex-1">
                    <button
                      type="button"
                      onClick={() => preview(document)}
                      className="block w-full truncate text-left text-sm font-medium text-blue-700 hover:underline"
                      title={document.filename}
                    >
                      {document.filename}
                    </button>
                    <p className="mt-0.5 text-xs text-slate-500">
                      {formatUploadedAt(document.uploaded_at)} · точность:{' '}
                      {formatConfidence(document.confidence)}
                      {document.ocr_text
                        ? ''
                        : ' · текст не распознан'}
                    </p>
                    <div className="mt-1.5 grid grid-cols-2 gap-1.5">
                      {onTabChange && (
                        <select
                          aria-label={`Раздел документа ${document.filename}`}
                          value={document.tab_key ?? 'other'}
                          disabled={!canEdit || busy}
                          onChange={(event) =>
                            onTabChange(document, event.target.value)
                          }
                          title="Выберите раздел — документ переедет в него сразу"
                          className="w-full min-w-0 rounded border border-slate-300 bg-white px-1.5 py-1 text-xs disabled:cursor-not-allowed disabled:bg-slate-50 disabled:text-slate-500"
                        >
                          <option value="other">Без раздела</option>
                          {SECTION_TABS.map((tab) => (
                            <option key={tab.key} value={tab.key}>
                              {tab.label}
                            </option>
                          ))}
                        </select>
                      )}
                      {onTypeChange && (
                        <select
                          aria-label={`Тип документа ${document.filename}`}
                          value={document.doc_type ?? 'Другое'}
                          disabled={!canEdit || busy}
                          onChange={(event) =>
                            onTypeChange(document, event.target.value)
                          }
                          title={
                            document.doc_type_manual
                              ? 'Тип задан вручную — автоматика его не изменит'
                              : `Источник типа: ${document.doc_type_source ?? 'неизвестен'}`
                          }
                          className={`w-full min-w-0 rounded border border-slate-300 bg-white px-1.5 py-1 text-xs disabled:cursor-not-allowed disabled:bg-slate-50 disabled:text-slate-500 ${
                            document.doc_type_manual ? 'font-medium text-blue-700' : ''
                          }`}
                        >
                          {document.doc_type &&
                            !documentTypes.includes(document.doc_type) && (
                              <option value={document.doc_type}>
                                {document.doc_type}
                              </option>
                            )}
                          {documentTypes.map((docType) => (
                            <option key={docType} value={docType}>
                              {docType}
                            </option>
                          ))}
                        </select>
                      )}
                    </div>
                    <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
                      <button
                        type="button"
                        onClick={() => preview(document)}
                        className="text-blue-600 hover:underline"
                      >
                        Просмотр
                      </button>
                      {document.ocr_text ? (
                        onShowText && (
                          <button
                            type="button"
                            onClick={() => {
                              onClose()
                              onShowText(document)
                            }}
                            className="text-blue-600 hover:underline"
                          >
                            Распознанный текст
                          </button>
                        )
                      ) : (
                        <span className="font-medium text-red-600">
                          Текст не распознан
                        </span>
                      )}
                      {canEdit && onDelete && (
                        <button
                          type="button"
                          onClick={() => onDelete(document)}
                          className="text-red-600 hover:underline"
                        >
                          Удалить
                        </button>
                      )}
                    </div>
                    {(!document.ocr_text ||
                      (document.confidence !== null &&
                        document.confidence < 0.5)) && (
                      <span className="mt-1 inline-block rounded bg-amber-100 px-1.5 py-0.5 text-[11px] font-medium text-amber-800">
                        Требует внимания
                      </span>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      </aside>
    </div>
  )
}
