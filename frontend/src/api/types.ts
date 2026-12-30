// Общие типы данных приложения.

export interface User {
  id: number
  email: string
  is_active: boolean
  // Ссылка на роль и её имя-зеркало для совместимости.
  role_id: number | null
  role: string
  // Нормальные атрибуты пользователя помимо email.
  last_name: string
  first_name: string
  middle_name: string
  position: string
  phone: string
  created_at: string
}

// ФИО пользователя одной строкой; пусто, если не заполнено.
export function formatUserName(
  user: Pick<User, 'last_name' | 'first_name' | 'middle_name'>,
): string {
  return [user.last_name, user.first_name, user.middle_name]
    .map((part) => part?.trim())
    .filter(Boolean)
    .join(' ')
}

// Роль пользователя в админ-панели.
// ФИО одной строкой для коротких подписей: «Фамилия И.О.», ИП — с маркером.
function shortPersonName(name: string): string {
  const parts = name
    .trim()
    .split(/\s+/)
    .map((part) => part.replace(/,/g, ''))
    .filter(Boolean)
  if (parts.length < 2 || parts.length > 4) return ''
  if (!parts.every((part) => /^[\p{L}-]+$/u.test(part))) return ''
  if (/^[\p{L}]\.$/u.test(parts[1])) return parts.join(' ')
  const initials = `${parts
    .slice(1)
    .map((part) => part[0]!.toUpperCase())
    .join('.')}.`
  return `${parts[0]} ${initials}`
}

// Короткое имя для списков: организациям без правовой формы,
// физлицам — инициалы, ИП — с маркером «ИП»; email возвращаем как есть.
export function formatShortName(name: string): string {
  const trimmed = (name || '').trim()
  if (!trimmed || trimmed.includes('@')) return trimmed
  const ipMatch = /^(индивидуальный предприниматель|ип)\s+/i.exec(trimmed)
  if (ipMatch) {
    const rest = trimmed.slice(ipMatch[0].length).trim()
    const person = shortPersonName(rest)
    return person ? `ИП ${person}` : `ИП ${rest}`
  }
  const orgPrefix =
    /^(общество с ограниченной ответственностью|публичное акционерное общество|акционерное общество|ооо|пао|ао|зао|оао)\s+/i
  const hadOrgForm =
    orgPrefix.test(trimmed) || /\s+(ооо|пао|ао|зао|оао)$/i.test(trimmed)
  const withoutPrefix = trimmed
    .replace(orgPrefix, '')
    .replace(/\s+(ооо|пао|ао|зао|оао)$/i, '')
    .trim()
  const wasQuoted = /^[«"“]/.test(withoutPrefix)
  const withoutOrg = withoutPrefix
    .replace(/^[«"“](.*)[»"”]$/, '$1')
    .trim()
  // Организация (была правовая форма или кавычки) — имя целиком, без инициалов.
  if (hadOrgForm || wasQuoted) return withoutOrg
  return shortPersonName(withoutOrg) || withoutOrg
}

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
  last_name: string
  first_name: string
  middle_name: string
  position: string
}

// Роли контрагента в сделке — по ролям участников в Saby (СБИС):
// перевозка (ЭТрН/ЭЗЗ/ПЭ/ЭР), торговля и аренда. Значение из OCR/Saby,
// которого нет в списке, в выпадашке показывается отдельным пунктом.
export const COUNTERPARTY_ROLES = [
  'Грузоотправитель',
  'Грузополучатель',
  'Перевозчик',
  'Экспедитор',
  'Субэкспедитор',
  'Заказчик',
  'Лицо, осуществляющее погрузку',
  'Продавец',
  'Покупатель',
  'Арендодатель',
  'Арендатор',
  'Партнер',
] as const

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
  // Долгоживущий токен обновления: клиент сам меняет по нему access-токен.
  refresh_token?: string | null
}

export type DealStatus = 'open' | 'complete'

// Разделы полей сделки: используются в бейджах списка и страницы сделки.
export const SECTION_TABS = [
  { key: 'transportations', label: 'Перевозки' },
  { key: 'counterparties', label: 'Контрагенты' },
  { key: 'drivers', label: 'Водители' },
  // Отдельной колонкой в списке не показываем: сводка требования и назначения
  // живёт в колонке vehicles через transport_summary.
  { key: 'vehicle_requirements', label: 'Требования к транспорту' },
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

export type CarrierType = 'own' | 'hired' | 'mixed'

// Кто экспедитор в сделке: external — внешняя компания, us — мы сами.
export type ExpeditorSide = '' | 'external' | 'us'

// Краткая карточка транспортного документа для списка сделок.
export interface TransportDocumentSummary {
  doc_type: string
  status: string
  number: string
  saby_doc_id: string | null
  created_at: string
}

// Комментарий сотрудника к документу сделки.
export interface DocumentComment {
  id: number
  deal_id: number
  document_id: number
  author_id: number
  author_email: string
  text: string
  created_at: string
}

export interface Deal {
  id: number
  number: number | null
  title: string
  // Техническое зеркало комплектности: open | complete.
  status: DealStatus
  status_id: number | null
  status_name: string
  status_code: string
  status_color: string
  owner_id: number
  owner_email: string
  owner_name: string
  is_owner: boolean
  assigned_to_id: number | null
  assigned_to_email: string
  is_assigned: boolean
  // Права текущего пользователя, рассчитанные сервером.
  can_edit: boolean
  can_assign: boolean
  // Источник заказа: '' — вручную, 'saby' — импортированная заявка.
  // is_new — бейджик NEW (от Saby, не назначен, начальный статус).
  source: string
  saby_doc_id: string | null
  is_new: boolean
  // Сценарий перевозки: влияет только на набор запрашиваемых документов.
  carrier_type: CarrierType
  has_expeditor: boolean
  expeditor_side: ExpeditorSide
  takes_ownership: boolean
  deleted_at: string | null
  required_transport_types: string[]
  transport_documents: TransportDocumentSummary[]
  // «Требуется: тент → Назначен: Свой (А123ВС)» или «… → Не назначен».
  transport_summary: string
  section_items: Record<string, string[]>
  checklist: Checklist
  // Вопросы перед отправкой: пустые ключевые поля + ошибки формата.
  problems_count: number
  format_problems_count: number
  // Первый раздел с проблемой — куда вести кликом по бейджу в списке.
  first_problem_tab: string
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
  return status === 'complete' ? 'Завершено' : 'Новый заказ'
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

// Значение списка автодополнения поля заказа.
export interface AutocompleteValue {
  id: number
  field_key: string
  value: string
  source: 'saby' | 'manual' | 'default' | string
  usage_count: number
}

// Все значения одного поля для страницы администрирования.
export interface AutocompleteList {
  field_key: string
  label: string
  values: AutocompleteValue[]
}

// Итог сбора значений из локальных сделок и документов Saby.
export interface AutocompleteSyncResult {
  created: Record<string, number>
  total: Record<string, number>
  documents_processed: number
  saby_error: string | null
  message: string
}
