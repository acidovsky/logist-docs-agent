import { client } from './client'
import type {
  Checklist,
  Deal,
  DealStatus,
  DocumentItem,
  DocumentStates,
  DocumentText,
} from './types'

// Поля для создания сделки.
export interface DealCreate {
  title: string
  description?: string
}

// Поля для частичного обновления сделки.
export interface DealUpdate {
  title?: string
  description?: string
  status?: DealStatus
}

// Список сделок текущего пользователя.
export async function getDeals(): Promise<Deal[]> {
  const response = await client.get<Deal[]>('/deals')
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

// Наличные документы всех сделок для списка.
export async function getDocumentStates(): Promise<DocumentStates> {
  const response = await client.get<DocumentStates>('/document-states')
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
): Promise<DocumentItem[]> {
  const formData = new FormData()
  files.forEach((file) => formData.append('files', file))
  const response = await client.post<DocumentItem[]>(
    `/deals/${dealId}/documents`,
    formData,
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
  const response = await client.get<Blob>(`/documents/${documentId}/file`, {
    responseType: 'blob',
  })
  const objectUrl = URL.createObjectURL(response.data)
  window.open(objectUrl, '_blank', 'noopener,noreferrer')
  window.setTimeout(() => URL.revokeObjectURL(objectUrl), 60_000)
}

// Удаление документа.
export async function deleteDocument(documentId: number): Promise<void> {
  await client.delete(`/documents/${documentId}`)
}
