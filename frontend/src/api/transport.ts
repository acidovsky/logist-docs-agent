import { client } from './client'
import type { CarrierType } from './types'

// Сценарий перевозки и требуемые типы документов.
export interface ScenarioInfo {
  deal_id: number
  carrier_type: CarrierType
  has_expeditor: boolean
  takes_ownership: boolean
  required_types: string[]
}

// Пункт маршрута заказа.
export interface RoutePoint {
  id: number
  deal_id: number
  kind: 'load' | 'unload'
  address: string
  planned_at: string | null
  contact: string
  comment: string
  sort_order: number
  created_at: string
  updated_at: string
}

// Предупреждение нашей проверки перед отправкой в Saby.
export interface SendWarningItem {
  field_key: string
  field_label: string
  message: string
}

// Структурированная ошибка Saby при отправке документа.
export interface SabySendErrorInfo {
  status: string
  message: string
  sabyMessage: string
  documentId: number | null
  docType: string
  fieldKey: string
  fieldLabel: string
  warnings: SendWarningItem[]
}

export function parseSabySendError(detail: unknown): SabySendErrorInfo | null {
  if (!detail || typeof detail !== 'object') return null
  const record = detail as Record<string, unknown>
  if (record.kind !== 'saby_error' && record.status !== 'Ошибка Saby') {
    return null
  }
  const rawWarnings = Array.isArray(record.warnings) ? record.warnings : []
  const warnings: SendWarningItem[] = rawWarnings
    .filter(
      (item): item is Record<string, unknown> =>
        !!item && typeof item === 'object',
    )
    .map((item) => ({
      field_key: typeof item.field_key === 'string' ? item.field_key : '',
      field_label: typeof item.field_label === 'string' ? item.field_label : '',
      message: typeof item.message === 'string' ? item.message : '',
    }))
    .filter((item) => item.message)
  const documentIdRaw = record.document_id ?? record.transport_document_id
  const documentId =
    typeof documentIdRaw === 'number'
      ? documentIdRaw
      : typeof documentIdRaw === 'string' && documentIdRaw.trim()
        ? Number(documentIdRaw)
        : null
  return {
    status: typeof record.status === 'string' && record.status ? record.status : 'Ошибка Saby',
    message: typeof record.message === 'string' ? record.message : '',
    sabyMessage:
      typeof record.saby_message === 'string' ? record.saby_message : '',
    documentId: Number.isFinite(documentId) ? documentId : null,
    docType: typeof record.doc_type === 'string' ? record.doc_type : '',
    fieldKey: typeof record.field_key === 'string' ? record.field_key : '',
    fieldLabel: typeof record.field_label === 'string' ? record.field_label : '',
    warnings,
  }
}

// Электронный транспортный документ (ЭЗЗ, ЭТрН, ПЭ, ЭР, ДО, путевой).
export interface TransportDocumentItem {
  id: number
  deal_id: number
  doc_type: string
  status: string
  route_point_id: number | null
  number: string
  saby_doc_id: string | null
  carrier_driver_row_id: string | null
  carrier_name: string
  carrier_phone: string
  // QR приходит готовым из Saby; локально мы его не генерируем.
  saby_qr_url: string
  // Реальное состояние документа в Saby (например, «Документ редактируется»)
  // и признак того, что локальные правки ещё не сохранены в черновике Saby.
  saby_state?: string
  saby_unsynced?: boolean
  payload: Record<string, unknown>
  // Предупреждения нашей проверки при отправке (не блокируют Saby).
  send_warnings?: SendWarningItem[]
  // Ответ/сообщение Saby по последней отправке.
  send_message?: string
  created_at: string
  updated_at: string
}

// QR перевозчика из Saby (если Saby его ещё не прислал — available=false).
export interface TransportQr {
  available: boolean
  qr_url: string
  message: string
}

// Событие истории заказа: действие сотрудника или событие транспорта.
export interface TimelineEventItem {
  id: number
  deal_id: number
  transport_document_id: number | null
  event_type: string
  title: string
  description: string
  occurred_at: string
  author_user_id: number | null
  // Кем совершено действие (для журнала действий сотрудников).
  author_name: string
  author_email: string
  payload: Record<string, unknown>
}

export const TRANSPORT_DOC_LABELS: Record<string, string> = {
  EZZ: 'Заказ-заявка (ЭЗЗ)',
  EPL: 'Путевой лист',
  ETRN: 'ЭТрН',
  PE: 'Поручение экспедитору (ПЭ)',
  ER: 'Экспедиторская расписка (ЭР)',
  DO: 'Договор перевозки',
}

export const TRANSPORT_STATUS_LABELS: Record<string, string> = {
  created: 'Создан',
  sent_to_saby: 'Отправлен',
  corrected: 'Скорректирован',
}

export async function getScenario(dealId: number): Promise<ScenarioInfo> {
  const response = await client.get<ScenarioInfo>(`/deals/${dealId}/scenario`)
  return response.data
}

export async function getRoutePoints(dealId: number): Promise<RoutePoint[]> {
  const response = await client.get<RoutePoint[]>(`/deals/${dealId}/route-points`)
  return response.data
}

export async function createRoutePoint(
  dealId: number,
  input: { kind: 'load' | 'unload'; address: string },
): Promise<RoutePoint> {
  const response = await client.post<RoutePoint>(
    `/deals/${dealId}/route-points`,
    input,
  )
  return response.data
}

export async function deleteRoutePoint(pointId: number): Promise<void> {
  await client.delete(`/route-points/${pointId}`)
}

export async function getTransportDocuments(
  dealId: number,
): Promise<TransportDocumentItem[]> {
  const response = await client.get<TransportDocumentItem[]>(
    `/deals/${dealId}/transport-documents`,
  )
  return response.data
}

export async function createTransportDocument(
  dealId: number,
  docType: string,
): Promise<TransportDocumentItem> {
  const response = await client.post<TransportDocumentItem>(
    `/deals/${dealId}/transport-documents`,
    { doc_type: docType },
  )
  return response.data
}

// Сгенерировать ЭТрН из заполненных полей — отдельный на каждый пункт выгрузки.
export async function generateEtrn(
  dealId: number,
): Promise<TransportDocumentItem[]> {
  const response = await client.post<TransportDocumentItem[]>(
    `/deals/${dealId}/transport-documents/generate-etrn`,
  )
  return response.data
}

// Отправка документа в Saby. Для ЭТрН предупреждения нашей проверки
// возвращаются в send_warnings и не блокируют отправку.
export async function sendTransportToSaby(
  documentId: number,
): Promise<TransportDocumentItem> {
  const response = await client.post<TransportDocumentItem>(
    `/transport-documents/${documentId}/send-to-saby`,
  )
  return response.data
}

// Принудительно сохранить текущие поля заказа в черновик документа Saby
// (кнопка «Сохранить» у черновика).
export async function saveTransportDraft(
  documentId: number,
): Promise<TransportDocumentItem> {
  const response = await client.post<TransportDocumentItem>(
    `/transport-documents/${documentId}/save-draft`,
  )
  return response.data
}

// Неразрешённая ошибка синхронизации с Saby.
export interface SyncErrorItem {
  id: number
  deal_id: number
  transport_document_id: number | null
  doc_type: string
  field_key: string
  // error — ошибка; warning — предупреждение (черновик в Saby ждёт подписи).
  kind: string
  message: string
  created_at: string
}

// Неразрешённые ошибки синхронизации сделки.
export async function getSyncErrors(dealId: number): Promise<SyncErrorItem[]> {
  const response = await client.get<SyncErrorItem[]>(`/deals/${dealId}/sync-errors`)
  return response.data
}

// Создать корректировку документа.
export async function correctTransportDocument(
  documentId: number,
): Promise<TransportDocumentItem> {
  const response = await client.post<TransportDocumentItem>(
    `/transport-documents/${documentId}/correct`,
  )
  return response.data
}

// Результат синхронизации экспедиторских документов из Saby.
export interface SyncExpeditorResult {
  found: number
  created: number
  skipped: number
}

// Подтянуть ПЭ/ЭР контрагентов сделки из Saby (ForwarderESD, роуминг).
export async function syncExpeditorDocuments(
  dealId: number,
): Promise<SyncExpeditorResult> {
  const response = await client.post<SyncExpeditorResult>(
    `/deals/${dealId}/transport-documents/sync-saby-expeditor`,
  )
  return response.data
}

// Подтянуть транспортные документы указанных типов из Saby по контрагентам сделки.
export async function syncDocumentsFromSaby(
  dealId: number,
  docTypes?: string[],
): Promise<SyncExpeditorResult> {
  const response = await client.post<SyncExpeditorResult>(
    `/deals/${dealId}/transport-documents/sync-saby`,
    docTypes ? { doc_types: docTypes } : {},
  )
  return response.data
}

// Результат обновления документа из Saby (состояние, ход подписания).
export interface RefreshSabyResult {
  document_id: number
  status: string
  state: string
  new_events: number
  auto_moved_to: string | null
}

// Обновить документ из Saby: состояние, события подписания, QR.
export async function refreshTransportDocument(
  documentId: number,
): Promise<RefreshSabyResult> {
  const response = await client.post<RefreshSabyResult>(
    `/transport-documents/${documentId}/refresh-saby`,
  )
  return response.data
}

// Результат сверки поля заказа с данными ЭТрН в Saby.
export interface EtrnFieldCheck {
  tab: string
  row_index?: number
  row_id?: string
  field_key: string
  field_label: string
  status: 'match' | 'mismatch' | 'missing'
  local: string
  etrn: string
  message: string
}

export interface EtrnReconciliation {
  fields: EtrnFieldCheck[]
  // Черновики Saby ещё перезаписываются — сверку пока не показываем.
  pending?: boolean
}

export async function getEtrnReconciliation(
  dealId: number,
): Promise<EtrnReconciliation> {
  const response = await client.get<EtrnReconciliation>(
    `/deals/${dealId}/etrn-reconciliation`,
  )
  return response.data
}

// Разрешить конфликт с Saby по полю: оставить наше значение или принять из Saby.
export async function resolveSyncConflict(
  dealId: number,
  fieldKey: string,
  choice: 'keep' | 'saby',
): Promise<{ resolved: boolean; applied_value: string | null }> {
  const response = await client.post<{
    resolved: boolean
    applied_value: string | null
  }>(`/deals/${dealId}/sync-conflicts/resolve`, { field_key: fieldKey, choice })
  return response.data
}

export async function getTransportQr(documentId: number): Promise<TransportQr> {
  const response = await client.get<TransportQr>(
    `/transport-documents/${documentId}/qr`,
  )
  return response.data
}

export async function getTimelineEvents(
  dealId: number,
): Promise<TimelineEventItem[]> {
  const response = await client.get<TimelineEventItem[]>(
    `/deals/${dealId}/timeline-events`,
  )
  return response.data
}
