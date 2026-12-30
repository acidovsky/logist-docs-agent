import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { getErrorMessage } from '../api/client'
import {
  addAutocompleteValue,
  deleteAutocompleteValue,
  getAutocompleteLists,
  syncAutocompleteFromSaby,
} from '../api/autocomplete'

const SOURCE_LABELS: Record<string, string> = {
  saby: 'Saby',
  manual: 'Вручную',
  default: 'Стартовый',
}

const SOURCE_CLASSES: Record<string, string> = {
  saby: 'border-blue-200 bg-blue-50 text-blue-700',
  manual: 'border-emerald-200 bg-emerald-50 text-emerald-700',
  default: 'border-slate-200 bg-slate-100 text-slate-600',
}

// Админ-страница списков автозаполнения полей заказа: просмотр, ручное
// дополнение/удаление и сбор значений из локальных заказов и документов Saby.
export default function AdminAutocomplete() {
  const queryClient = useQueryClient()
  const [activeField, setActiveField] = useState('тип_тс')
  const [newValue, setNewValue] = useState('')
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [sabyWarning, setSabyWarning] = useState('')

  const listsQuery = useQuery({
    queryKey: ['autocomplete-lists'],
    queryFn: getAutocompleteLists,
  })

  function invalidateLists(): void {
    queryClient.invalidateQueries({ queryKey: ['autocomplete-lists'] })
    queryClient.invalidateQueries({ queryKey: ['autocomplete-suggestions'] })
  }

  const addMutation = useMutation({
    mutationFn: (vars: { fieldKey: string; value: string }) =>
      addAutocompleteValue(vars.fieldKey, vars.value),
    onSuccess: () => {
      setNewValue('')
      setError('')
      setNotice('Значение добавлено.')
      invalidateLists()
    },
    onError: (mutationError: unknown) => {
      setNotice('')
      setError(getErrorMessage(mutationError))
    },
  })

  const deleteMutation = useMutation({
    mutationFn: (valueId: number) => deleteAutocompleteValue(valueId),
    onSuccess: () => {
      setError('')
      setNotice('Значение удалено.')
      invalidateLists()
    },
    onError: (mutationError: unknown) => {
      setNotice('')
      setError(getErrorMessage(mutationError))
    },
  })

  const syncMutation = useMutation({
    mutationFn: () => syncAutocompleteFromSaby(),
    onSuccess: (result) => {
      setError('')
      setNotice(result.message || 'Списки обновлены из Saby.')
      setSabyWarning(result.saby_error ?? '')
      invalidateLists()
    },
    onError: (mutationError: unknown) => {
      setNotice('')
      setSabyWarning('')
      setError(getErrorMessage(mutationError))
    },
  })

  function submitAdd(): void {
    const value = newValue.trim()
    if (!value || addMutation.isPending) return
    addMutation.mutate({ fieldKey: activeField, value })
  }

  if (listsQuery.isLoading) {
    return <p className="text-slate-600">Загрузка…</p>
  }
  if (listsQuery.isError) {
    return (
      <p className="text-red-600">
        {getErrorMessage(listsQuery.error)}
      </p>
    )
  }

  const lists = listsQuery.data ?? []
  const activeList =
    lists.find((item) => item.field_key === activeField) ?? lists[0]

  return (
    <section className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold">Автозаполнение полей</h1>
          <p className="mt-1 max-w-3xl text-sm text-slate-600">
            Подсказки при вводе полей заказа (тип ТС, тип владения, марка,
            вид тары, способ упаковки, состояние груза). Пользователь может
            выбрать значение из списка или написать своё. Списки хранятся
            локально; значения из Saby собираются из XML документов ЭТрН и
            уже сохранённых заказов.
          </p>
        </div>
        <button
          type="button"
          disabled={syncMutation.isPending}
          onClick={() => syncMutation.mutate()}
          title="Соберёт значения из локальных заказов и документов Saby (может занять до минуты)"
          className="rounded bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {syncMutation.isPending ? 'Обновляем из Saby…' : 'Обновить из Saby'}
        </button>
      </div>

      {error && (
        <p className="rounded border border-red-200 bg-red-50 p-3 text-sm text-red-700">
          {error}
        </p>
      )}
      {sabyWarning && (
        <p className="rounded border border-amber-200 bg-amber-50 p-3 text-sm text-amber-800">
          Saby: {sabyWarning}
        </p>
      )}
      {notice && (
        <p className="rounded border border-emerald-200 bg-emerald-50 p-3 text-sm text-emerald-800">
          {notice}
        </p>
      )}

      <div className="flex flex-wrap gap-2">
        {lists.map((item) => {
          const selected = item.field_key === activeList?.field_key
          return (
            <button
              key={item.field_key}
              type="button"
              onClick={() => {
                setActiveField(item.field_key)
                setNotice('')
                setError('')
              }}
              className={`rounded-lg border px-3 py-2 text-sm ${
                selected
                  ? 'border-blue-500 bg-blue-50 font-medium text-blue-800'
                  : 'border-slate-200 bg-white text-slate-700 hover:bg-slate-50'
              }`}
            >
              {item.label}
              <span className="ml-1.5 text-xs text-slate-400">
                {item.values.length}
              </span>
            </button>
          )
        })}
      </div>

      {activeList && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-2">
            <input
              type="text"
              value={newValue}
              placeholder={`Добавить значение в «${activeList.label}»…`}
              onChange={(event) => setNewValue(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter') submitAdd()
              }}
              className="min-w-64 flex-1 rounded border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-blue-500 focus:outline-none"
            />
            <button
              type="button"
              disabled={!newValue.trim() || addMutation.isPending}
              onClick={submitAdd}
              className="rounded bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {addMutation.isPending ? 'Добавляем…' : 'Добавить'}
            </button>
          </div>

          <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
            <table className="min-w-full border-collapse text-left text-sm">
              <thead>
                <tr className="border-b border-slate-200 bg-slate-50 text-slate-600">
                  <th className="px-3 py-2 font-medium">Значение</th>
                  <th className="px-3 py-2 font-medium">Источник</th>
                  <th className="px-3 py-2 font-medium">Использований</th>
                  <th className="px-3 py-2 font-medium">Действия</th>
                </tr>
              </thead>
              <tbody>
                {activeList.values.length === 0 && (
                  <tr>
                    <td colSpan={4} className="px-3 py-4 text-center text-slate-500">
                      Список пуст — добавьте значение или обновите из Saby.
                    </td>
                  </tr>
                )}
                {activeList.values.map((item) => (
                  <tr
                    key={item.id}
                    className="border-b border-slate-100 last:border-0"
                  >
                    <td className="px-3 py-2 text-slate-800">{item.value}</td>
                    <td className="px-3 py-2">
                      <span
                        className={`inline-block rounded border px-2 py-0.5 text-xs ${
                          SOURCE_CLASSES[item.source] ??
                          'border-slate-200 bg-slate-100 text-slate-600'
                        }`}
                      >
                        {SOURCE_LABELS[item.source] ?? item.source}
                      </span>
                    </td>
                    <td className="px-3 py-2 text-slate-500">
                      {item.usage_count}
                    </td>
                    <td className="px-3 py-2">
                      <button
                        type="button"
                        disabled={deleteMutation.isPending}
                        onClick={() => deleteMutation.mutate(item.id)}
                        className="text-red-600 hover:underline disabled:opacity-50"
                      >
                        Удалить
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </section>
  )
}
