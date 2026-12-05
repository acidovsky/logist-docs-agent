import { client } from './client'
import type { Role } from './types'

// Роли для выбора в админ-панели.
export async function listRoles(includeInactive = false): Promise<Role[]> {
  const response = await client.get<Role[]>('/roles', {
    params: includeInactive ? { include_inactive: true } : {},
  })
  return response.data
}
