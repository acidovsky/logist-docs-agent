import { client } from './client'

// Настройки отображения хранятся в профиле пользователя на бэкенде.
// Каждая страница присылает только свой раздел, сервер объединяет ключи.

// Фильтры сделок в том виде, в котором они лежат в JSON.
export interface SavedDealFilters {
  query: string
  mineOnly: boolean
  openOnly: boolean
  hiddenStatuses: string[]
}

export interface SavedTableSection {
  filters?: unknown
  columns?: Record<string, boolean>
}

export interface UserSettings {
  deals?: SavedTableSection
  saby?: SavedTableSection
  [key: string]: unknown
}

// Загрузить настройки текущего пользователя.
export async function getMySettings(): Promise<UserSettings> {
  const response = await client.get<UserSettings>('/users/me/settings')
  return response.data
}

// Сохранить раздел настроек текущего пользователя.
export async function saveMySettings(
  settings: UserSettings,
): Promise<UserSettings> {
  const response = await client.put<UserSettings>('/users/me/settings', settings)
  return response.data
}
