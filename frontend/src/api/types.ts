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

// Подпись и цвет статуса сделки, общие для списка и карточки.
export function getDealStatusLabel(status: DealStatus): string {
  return status === 'complete' ? 'Комплектная' : 'Открыта'
}

export function getDealStatusClass(status: DealStatus): string {
  return status === 'complete'
    ? 'rounded bg-green-100 px-2 py-1 text-xs text-green-800'
    : 'rounded bg-amber-100 px-2 py-1 text-xs text-amber-800'
}

// Распознанный текст конкретного документа.
export interface DocumentText {
  document_id: number
  ocr_text: string
}

export interface Checklist {
  present: string[]
  missing: string[]
}
