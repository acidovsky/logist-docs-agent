import { client } from './client'
import type { UserProfileInput } from './auth'
import type { AssignableUser, User } from './types'

// Все пользователи для админ-панели.
export async function listUsers(): Promise<User[]> {
  const response = await client.get<User[]>('/users')
  return response.data
}

// Активные пользователи для назначения на сделку.
export async function listAssignableUsers(): Promise<AssignableUser[]> {
  const response = await client.get<AssignableUser[]>('/users/assignable')
  return response.data
}

// Сменить роль пользователя (только администратор).
export async function updateUserRole(
  userId: number,
  roleId: number,
): Promise<User> {
  const response = await client.patch<User>(`/users/${userId}/role`, {
    role_id: roleId,
  })
  return response.data
}

// Изменить ФИО, должность и телефон пользователя (только администратор).
export async function updateUserProfile(
  userId: number,
  input: UserProfileInput,
): Promise<User> {
  const response = await client.patch<User>(`/users/${userId}`, input)
  return response.data
}
