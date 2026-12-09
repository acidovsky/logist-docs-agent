import { client } from './client'

// Состояние обработки одной тестовой сделки.
export interface TestRunDeal {
  id: number
  title: string
  document_count: number
  state: 'pending' | 'running' | 'done' | 'error'
  documents: number | null
  documents_failed: number
  type_changes: number
  restored_manual: number
  extracted_fields: number
  rolled_back: boolean
  before: Record<string, number>
  after: Record<string, number>
  error: string | null
}

// Доступность модели извлечения полей.
export interface TestRunDeepSeek {
  configured: boolean
  retry_in: number
  ollama_enabled: boolean
}

// Фоновое задание прогона.
export interface TestRunJob {
  status: 'idle' | 'running' | 'done' | 'error'
  started_at: string | null
  finished_at: string | null
  total_deals: number
  processed_deals: number
  current_deal_id: number | null
  current_deal_title: string
  current_message: string
  current_stage: string
  current_document: string | null
  current_document_index: number | null
  current_document_total: number | null
  deals: TestRunDeal[]
  error: string | null
}

export interface TestRunState {
  job: TestRunJob
  targets: TestRunDeal[]
  deepseek: TestRunDeepSeek
}

// Текущий статус прогона тестовых сделок.
export async function getTestRun(): Promise<TestRunState> {
  const response = await client.get<TestRunState>('/admin/test-run')
  return response.data
}

// Запустить полный прогон 13 тестовых сделок.
export async function startTestRun(): Promise<TestRunState> {
  const response = await client.post<TestRunState>('/admin/test-run')
  return response.data
}
