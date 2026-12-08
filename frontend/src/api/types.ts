// Общие типы данных приложения.

export interface User {
  id: number
  email: string
  is_active: boolean
  // Ссылка на роль и её имя-зеркало для совместимости.
  role_id: number | null
  role: string
  created_at: string
}

// Роль пользователя в админ-панели.
export interface Role {
  id: number
  name: string
  description: string
  is_system: boolean
  is_active: boolean
  created_at: string
}

// Статус сделки, общий для всех сделок.
export interface Status {
  id: number
  name: string
  code: string | null
  sort_order: number
  color: string
  is_active: boolean
  created_at: string
}

// Короткая карточка пользователя для назначения на сделку.
export interface AssignableUser {
  id: number
  email: string
}

// Подсказка раздела по типу документа (совпадает с doc_routing.py).
export const DOCUMENT_TYPE_TABS: Record<string, string> = {
  СТС: 'vehicles',
  ВУ: 'drivers',
  Паспорт: 'drivers',
  ДОПОГ: 'drivers',
  Анкета: 'drivers',
  ТТН: 'transportations',
  CMR: 'transportations',
  Счёт: 'cost',
  УПД: 'cost',
  Корректировка: 'cost',
  'Акт сверки': 'cost',
  Акт: 'cost',
  Реквизиты: 'counterparties',
  'Выписка ЕГРН': 'counterparties',
  Уведомление: 'counterparties',
  'Коммерческое предложение': 'counterparties',
}

export interface Token {
  access_token: string
  token_type: string
}

export type DealStatus = 'open' | 'complete'

// Разделы полей сделки: используются в бейджах списка и страницы сделки.
export const SECTION_TABS = [
  { key: 'transportations', label: 'Перевозки' },
  { key: 'counterparties', label: 'Контрагенты' },
  { key: 'drivers', label: 'Водители' },
  { key: 'vehicles', label: 'Транспорт' },
  { key: 'cargo', label: 'Груз' },
  { key: 'route', label: 'Маршрут' },
  { key: 'cost', label: 'Стоимость' },
  { key: 'events', label: 'События' },
] as const

export interface Checklist {
  present: string[]
  missing: string[]
  present_keys: string[]
  missing_keys: string[]
}

// Шаг финансовой цепочки: заполняется автоматически по документам сделки.
export interface FinancialChainStep {
  key: string
  label: string
  status: 'done' | 'pending'
  count: number
  filenames: string[]
}

export interface Deal {
  id: number
  title: string
  // Техническое зеркало комплектности: open | complete.
  status: DealStatus
  status_id: number | null
  status_name: string
  status_color: string
  owner_id: number
  owner_email: string
  is_owner: boolean
  assigned_to_id: number | null
  assigned_to_email: string
  is_assigned: boolean
  // Права текущего пользователя, рассчитанные сервером.
  can_edit: boolean
  can_assign: boolean
  checklist: Checklist
  // Автоматические статусы финансовой цепочки по документам сделки.
  financial_chain: FinancialChainStep[]
  // Документы с типом «Другое» (как в таблице документов).
  other_count: number
  // Число записей со значениями в каждом разделе полей.
  tab_counts: Record<string, number>
  // Названия документов по разделам. Ключ 'other' — документы без раздела.
  documents: Record<string, string[]>
  created_at: string
  updated_at: string
}

export interface DocumentItem {
  id: number
  deal_id: number
  doc_type: string | null
  filename: string
  file_path: string
  tab_key: string | null
  tab_label: string
  ocr_text: string | null
  confidence: number | null
  // Откуда взялся тип: ocr, filename, header, context, llm или manual.
  doc_type_source: string | null
  // Ручной тип не перезаписывается автоматической классификацией.
  doc_type_manual: boolean
  uploaded_at: string
}

// Резервный список на случай недоступности API типов (совпадает с backend).
export const FALLBACK_DOCUMENT_TYPES: string[] = [
  'ТТН',
  'CMR',
  'Счёт',
  'УПД',
  'Корректировка',
  'Акт сверки',
  'Акт',
  'СТС',
  'Паспорт',
  'ВУ',
  'ДОПОГ',
  'Договор',
  'Реквизиты',
  'Выписка ЕГРН',
  'Уведомление',
  'Анкета',
  'Коммерческое предложение',
  'Другое',
]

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

// Источник значения поля: OCR документа, ручной ввод, Saby или системное значение.
export type FieldSource = 'ocr' | 'manual' | 'system' | 'saby' | 'empty'

export interface FieldValue {
  key: string
  label: string
  value: string | null
  confidence: number | null
  source: FieldSource
  source_document_id: number | null
}

// Одна запись внутри вкладки (например, одно транспортное средство).
export interface FieldRow {
  id: string
  values: FieldValue[]
}

// Вкладка, соответствующая листу исходной таблицы ODS.
export interface FieldTab {
  key: string
  label: string
  rows: FieldRow[]
}

// Все поля сделки по вкладкам.
export interface DealFields {
  deal_id: number
  tabs: FieldTab[]
}

// Распознанный текст конкретного документа.
export interface DocumentText {
  document_id: number
  ocr_text: string
}

// Входящий документ Saby, из которого получен контрагент.
export interface SabyDocument {
  id: string
  type: string
  type_name: string
  number: string
  date: string
  state: string
}

// Контрагент из входящих документов Saby.
export interface SabyCounterparty {
  inn: string
  kpp: string
  name: string
  full_name: string
  address: string
  kind: string
  edo_id: string
  documents_count: number
  document_types: Record<string, number>
  last_document_date: string
  documents: SabyDocument[]
}

// Тип документа Saby, доступный приложению.
export interface SabyTypeSummary {
  code: string
  name: string
  documents_count: number
}

// Строка списка документов Saby.
export interface SabyDocumentItem {
  id: string
  type: string
  type_name: string
  number: string
  date: string
  state: string
  name: string
  party_name: string
  party_inn: string
}

// Карточка документа Saby с реквизитами и ссылками на файлы.
export interface SabyDocumentDetail {
  id: string
  type: string
  type_name: string
  number: string
  date: string
  state: string
  name: string
  pdf_url: string
  archive_url: string
  party_name: string
  party_inn: string
  raw: Record<string, unknown>
}
