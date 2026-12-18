import { client } from './client'

// Статус подключения организации к Saby (админ-страница).
export interface SabyConnectionStatus {
  connected: boolean
  // Откуда ключи: 'env' — переменные окружения, 'file' — saby/.saby.local.json.
  source: 'env' | 'file' | 'none'
  credentials_file: string
  credentials_file_exists: boolean
  env_names: string[]
}

// Результат проверки соединения с Saby.
export interface SabyConnectionCheck {
  ok: boolean
  message: string
}

export async function getSabyConnectionStatus(): Promise<SabyConnectionStatus> {
  const response = await client.get<SabyConnectionStatus>(
    '/admin/saby-connection',
  )
  return response.data
}

export async function checkSabyConnection(): Promise<SabyConnectionCheck> {
  const response = await client.post<SabyConnectionCheck>(
    '/admin/saby-connection/check',
  )
  return response.data
}
