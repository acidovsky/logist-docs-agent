import { client } from './client'
import type {
  Checklist,
  Deal,
  DealFields,
  DealStatus,
  DocumentItem,
  DocumentText,
  SabyCounterparty,
  SabyDocumentDetail,
  SabyDocumentItem,
  SabyTypeSummary,
} from './types'

// Поля для создания заказа.
export interface DealCreate {
  title: string
  carrier_type?: 'own' | 'hired' | 'mixed'
  has_expeditor?: boolean
  takes_ownership?: boolean
}

// Поля для частичного обновления заказа.
export interface DealUpdate {
  title?: string
  // Канонический статус из справочника.
  status_id?: number | null
  // Устаревшее поле комплектности: open | complete.
  status?: DealStatus
  // null снимает назначение.
  assigned_to_id?: number | null
  // Сценарий перевозки.
  carrier_type?: 'own' | 'hired' | 'mixed'
  has_expeditor?: boolean
  takes_ownership?: boolean
}

// Фильтры списка сделок.
export interface DealFilters {
  mine?: boolean
  open?: boolean
}

// Список сделок с учётом фильтров «мои» и «открытые».
export async function getDeals(filters: DealFilters = {}): Promise<Deal[]> {
  const response = await client.get<Deal[]>('/deals', { params: filters })
  return response.data
}

// Создание сделки.
export async function createDeal(input: DealCreate): Promise<Deal> {
  const response = await client.post<Deal>('/deals', input)
  return response.data
}

// Детали сделки.
export async function getDeal(dealId: number): Promise<Deal> {
  const response = await client.get<Deal>(`/deals/${dealId}`)
  return response.data
}

// Частичное обновление сделки.
export async function updateDeal(dealId: number, input: DealUpdate): Promise<Deal> {
  const response = await client.patch<Deal>(`/deals/${dealId}`, input)
  return response.data
}

// Удаление сделки.
export async function deleteDeal(dealId: number): Promise<void> {
  await client.delete(`/deals/${dealId}`)
}

// Документы сделки.
export async function getDocuments(dealId: number): Promise<DocumentItem[]> {
  const response = await client.get<DocumentItem[]>(`/deals/${dealId}/documents`)
  return response.data
}

// Чек-лист комплектности.
export async function getChecklist(dealId: number): Promise<Checklist> {
  const response = await client.get<Checklist>(`/deals/${dealId}/checklist`)
  return response.data
}

// Загрузка нескольких файлов в сделку.
export async function uploadDocuments(
  dealId: number,
  files: File[],
  tab: string,
): Promise<DocumentItem[]> {
  const formData = new FormData()
  files.forEach((file) => formData.append('files', file))
  const response = await client.post<DocumentItem[]>(
    `/deals/${dealId}/documents`,
    formData,
    { params: { tab } },
  )
  return response.data
}

// Скачать чек-лист в CSV. Файл качается с токеном через blob.
export async function downloadChecklistCsv(dealId: number): Promise<void> {
  const response = await client.get<Blob>(`/deals/${dealId}/checklist/export`, {
    responseType: 'blob',
  })
  const objectUrl = URL.createObjectURL(response.data)
  const link = document.createElement('a')
  link.href = objectUrl
  link.download = `checklist_${dealId}.csv`
  document.body.appendChild(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(objectUrl), 60_000)
}

// Распознанный текст документа.
export async function getDocumentText(documentId: number): Promise<DocumentText> {
  const response = await client.get<DocumentText>(`/documents/${documentId}/text`)
  return response.data
}

// Открыть исходный файл в новой вкладке. Токен передаётся заголовком,
// поэтому обычная ссылка не подойдёт — качаем blob и открываем через объектный URL.
export async function openDocumentFile(documentId: number): Promise<void> {
  const objectUrl = await getDocumentFileUrl(documentId)
  window.open(objectUrl, '_blank', 'noopener,noreferrer')
  window.setTimeout(() => URL.revokeObjectURL(objectUrl), 60_000)
}

// Скачать файл документа и вернуть объектный URL для встроенного просмотрщика.
// Вызывающий код обязан отозвать URL после использования.
export async function getDocumentFileUrl(documentId: number): Promise<string> {
  const response = await client.get<Blob>(`/documents/${documentId}/file`, {
    responseType: 'blob',
  })
  return URL.createObjectURL(response.data)
}

// Все допустимые типы документов (для ручной корректировки).
export async function getDocumentTypes(): Promise<string[]> {
  const response = await client.get<string[]>('/document-types')
  return response.data
}

// Ручная смена типа документа.
export async function updateDocumentType(
  documentId: number,
  docType: string,
): Promise<DocumentItem> {
  const response = await client.patch<DocumentItem>(
    `/documents/${documentId}/type`,
    { doc_type: docType },
  )
  return response.data
}

// Ручной перенос документа в раздел. 'other' — вкладка «Другое».
export async function updateDocumentTab(
  documentId: number,
  tab: string,
): Promise<DocumentItem> {
  const response = await client.patch<DocumentItem>(
    `/documents/${documentId}/tab`,
    { tab },
  )
  return response.data
}

// Удаление документа.
export async function deleteDocument(documentId: number): Promise<void> {
  await client.delete(`/documents/${documentId}`)
}

// Все вкладки и поля сделки.
export async function getDealFields(dealId: number): Promise<DealFields> {
  const response = await client.get<DealFields>(`/deals/${dealId}/fields`)
  return response.data
}

// Параметры ручного обновления одного поля.
export interface FieldValueInput {
  tab: string
  row_id: string
  field_key: string
  value: string | null
}

// Сохранить значение поля, введённое пользователем.
export async function updateDealField(
  dealId: number,
  input: FieldValueInput,
): Promise<DealFields> {
  const response = await client.patch<DealFields>(
    `/deals/${dealId}/fields/values`,
    input,
  )
  return response.data
}

// Добавить строку во вкладку.
export async function addFieldRow(
  dealId: number,
  tab: string,
): Promise<DealFields> {
  const response = await client.post<DealFields>(
    `/deals/${dealId}/fields/rows`,
    { tab },
  )
  return response.data
}

// Удалить строку из вкладки.
export async function deleteFieldRow(
  dealId: number,
  tab: string,
  rowId: string,
): Promise<DealFields> {
  const response = await client.delete<DealFields>(
    `/deals/${dealId}/fields/rows/${encodeURIComponent(rowId)}`,
    { params: { tab } },
  )
  return response.data
}

// Параметры запроса контрагентов из входящих документов Saby.
export interface SabyQuery {
  date_from?: string
  date_to?: string
  refresh?: boolean
}

// Список контрагентов из входящих документов Saby.
export async function getSabyCounterparties(
  params: SabyQuery = {},
): Promise<SabyCounterparty[]> {
  const response = await client.get<SabyCounterparty[]>(
    '/saby/counterparties',
    { params },
  )
  return response.data
}

// Перенести выбранных контрагентов в карточку сделки.
export async function importSabyCounterparties(
  dealId: number,
  input: SabyQuery & { inns: string[] },
): Promise<DealFields> {
  const response = await client.post<DealFields>(
    `/deals/${dealId}/saby/counterparties`,
    input,
  )
  return response.data
}

// Типы документов Saby, доступные приложению.
export async function getSabyTypes(params: SabyQuery = {}): Promise<SabyTypeSummary[]> {
  const response = await client.get<SabyTypeSummary[]>('/saby/types', { params })
  return response.data
}

// Документы Saby за период: все типы или один выбранный.
export async function getSabyDocuments(
  params: SabyQuery & { type?: string } = {},
): Promise<SabyDocumentItem[]> {
  const response = await client.get<SabyDocumentItem[]>('/saby/documents', { params })
  return response.data
}

// Карточка документа Saby с реквизитами и ссылками на файлы.
export async function getSabyDocumentDetail(
  documentId: string,
): Promise<SabyDocumentDetail> {
  const response = await client.get<SabyDocumentDetail>('/saby/documents/detail', {
    params: { document_id: documentId },
  })
  return response.data
}

// Открыть PDF или XML-архив документа Saby через backend-прокси.
export async function openSabyDocumentFile(
  documentId: string,
  kind: 'pdf' | 'archive',
): Promise<void> {
  const response = await client.get<Blob>('/saby/documents/file', {
    params: { document_id: documentId, kind },
    responseType: 'blob',
  })
  const objectUrl = URL.createObjectURL(response.data)
  window.open(objectUrl, '_blank', 'noopener,noreferrer')
  window.setTimeout(() => URL.revokeObjectURL(objectUrl), 60_000)
}
