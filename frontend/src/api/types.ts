// Общие типы данных приложения.

export interface User {
  id: number
  email: string
  is_active: boolean
  created_at: string
}

export interface Token {
  access_token: string
  token_type: string
}

export type DealStatus = 'open' | 'complete'

export interface Deal {
  id: number
  title: string
  description: string | null
  status: DealStatus
  owner_id: number
  created_at: string
  updated_at: string
}

export interface DocumentItem {
  id: number
  deal_id: number
  doc_type: string | null
  filename: string
  file_path: string
  ocr_text: string | null
  confidence: number | null
  uploaded_at: string
}

// Порог, ниже которого уверенность распознавания считается низкой.
const LOW_CONFIDENCE_THRESHOLD = 0.8

// Подпись уверенности: прочерк, если значение не распознано.
export function formatConfidence(confidence: number | null): string {
  return confidence === null ? '—' : `${Math.round(confidence * 100)}%`
}

// Подсветка низкой уверенности в списке документов.
export function getConfidenceClass(confidence: number | null): string {
  if (confidence === null) return 'text-slate-500'
  return confidence < LOW_CONFIDENCE_THRESHOLD
    ? 'rounded bg-red-100 px-2 py-1 font-medium text-red-700'
    : 'rounded bg-green-50 px-2 py-1 text-slate-700'
}

// Читаемая локальная дата загрузки документа.
export function formatUploadedAt(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return new Intl.DateTimeFormat('ru-RU', {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  }).format(date)
}

// Подпись и цвет статуса сделки, общие для списка и карточки.
export function getDealStatusLabel(status: DealStatus): string {
  return status === 'complete' ? 'Комплектная' : 'Открыта'
}

export function getDealStatusClass(status: DealStatus): string {
  return status === 'complete'
    ? 'rounded bg-green-100 px-2 py-1 text-xs text-green-800'
    : 'rounded bg-amber-100 px-2 py-1 text-xs text-amber-800'
}

// Заготовка для будущих извлечённых полей сделки.
export interface ExtractedField {
  key: string
  label: string
  value: string | null
  confidence?: number | null
}

// Распознанный текст конкретного документа.
export interface DocumentText {
  document_id: number
  ocr_text: string
}

// Наличные типы документов по сделкам для списка.
export type DocumentStates = Record<string, string[]>

export interface Checklist {
  present: string[]
  missing: string[]
}
