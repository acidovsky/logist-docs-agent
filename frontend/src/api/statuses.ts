import { client } from './client'
import type { Status } from './types'

// Справочник статусов сделок. includeInactive доступен только администратору.
export async function listStatuses(includeInactive = false): Promise<Status[]> {
  const response = await client.get<Status[]>('/statuses', {
    params: includeInactive ? { include_inactive: true } : {},
  })
  return response.data
}

export interface StatusCreate {
  name: string
  color: string
  sort_order?: number
}

export interface StatusUpdate {
  name?: string
  color?: string
  sort_order?: number
  is_active?: boolean
}

// Создать статус (только администратор).
export async function createStatus(input: StatusCreate): Promise<Status> {
  const response = await client.post<Status>('/statuses', input)
  return response.data
}

// Изменить статус (только администратор).
export async function updateStatus(
  statusId: number,
  input: StatusUpdate,
): Promise<Status> {
  const response = await client.patch<Status>(`/statuses/${statusId}`, input)
  return response.data
}

// Мягко удалить статус: он остаётся в истории, но скрыт из выбора.
export async function deleteStatus(statusId: number): Promise<void> {
  await client.delete(`/statuses/${statusId}`)
}
