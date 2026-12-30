import { client } from './client'
import type {
  AutocompleteList,
  AutocompleteSyncResult,
  AutocompleteValue,
} from './types'

// Поля заказа, для которых работает автодополнение при вводе.
export const AUTOCOMPLETE_FIELD_KEYS = new Set<string>([
  'тип_тс',
  'тип_владения',
  'марка',
  'вид_тары',
  'способ_упаковки',
  'состояние_груза',
])

export async function getAutocompleteSuggestions(
  fieldKey: string,
  query = '',
  limit = 50,
): Promise<string[]> {
  const response = await client.get<string[]>(
    `/autocomplete/suggestions/${encodeURIComponent(fieldKey)}`,
    { params: { q: query, limit } },
  )
  return response.data
}

export async function getAutocompleteLists(): Promise<AutocompleteList[]> {
  const response = await client.get<AutocompleteList[]>('/autocomplete/lists')
  return response.data
}

export async function addAutocompleteValue(
  fieldKey: string,
  value: string,
): Promise<AutocompleteValue> {
  const response = await client.post<AutocompleteValue>(
    `/autocomplete/values/${encodeURIComponent(fieldKey)}`,
    { value },
  )
  return response.data
}

export async function deleteAutocompleteValue(valueId: number): Promise<void> {
  await client.delete(`/autocomplete/values/${valueId}`)
}

export async function syncAutocompleteFromSaby(
  params: { date_from?: string; date_to?: string; limit_documents?: number } = {},
): Promise<AutocompleteSyncResult> {
  const response = await client.post<AutocompleteSyncResult>(
    '/autocomplete/sync-saby',
    params,
  )
  return response.data
}
