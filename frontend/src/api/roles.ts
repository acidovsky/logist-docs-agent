import { client } from './client'
import type { Role } from './types'

// Ячейка матрицы «роль × статус»: что роль может делать со сделкой в статусе.
export interface RoleAccessItem {
  status_id: number
  can_view: boolean
  can_edit: boolean
}

export interface RoleCreate {
  name: string
  description: string
}

export interface RoleUpdate {
  description?: string
  is_active?: boolean
}

// Список ролей для админ-панели.
export async function listRoles(includeInactive = false): Promise<Role[]> {
  const response = await client.get<Role[]>('/roles', {
    params: includeInactive ? { include_inactive: true } : {},
  })
  return response.data
}

// Создать роль: бэкенд сразу заполнит для неё строки матрицы.
export async function createRole(input: RoleCreate): Promise<Role> {
  const response = await client.post<Role>('/roles', input)
  return response.data
}

// Обновить описание или активность роли.
export async function updateRole(
  roleId: number,
  input: RoleUpdate,
): Promise<Role> {
  const response = await client.patch<Role>(`/roles/${roleId}`, input)
  return response.data
}

// Удалить роль, если она не системная и не назначена пользователям.
export async function deleteRole(roleId: number): Promise<void> {
  await client.delete(`/roles/${roleId}`)
}

// Матрица доступа роли ко всем статусам.
export async function getRoleAccess(roleId: number): Promise<RoleAccessItem[]> {
  const response = await client.get<RoleAccessItem[]>(`/roles/${roleId}/access`)
  return response.data
}

// Сохранить матрицу доступа целиком.
export async function saveRoleAccess(
  roleId: number,
  items: RoleAccessItem[],
): Promise<RoleAccessItem[]> {
  const response = await client.put<RoleAccessItem[]>(
    `/roles/${roleId}/access`,
    { items },
  )
  return response.data
}
