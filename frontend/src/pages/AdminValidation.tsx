import { Fragment, useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { getErrorMessage } from '../api/client'
import { listStatuses } from '../api/statuses'
import {
  VALIDATION_CHECKS,
  getValidationSettings,
  saveValidationSettings,
  type ValidationSettings,
} from '../api/validation'

// Админ-страница правил ошибок: что считается ошибкой при работе системы
// и как это различается по статусам сделок. Колонка «По умолчанию» —
// глобальные правила; колонки статусов — их переопределения
// (пустой флажок с приглушением = наследуется от глобальной колонки).
export default function AdminValidation() {
  const queryClient = useQueryClient()
  const [draft, setDraft] = useState<ValidationSettings | null>(null)
  const [savedMessage, setSavedMessage] = useState('')
  const [error, setError] = useState('')

  const statusesQuery = useQuery({
    queryKey: ['statuses', 'all'],
    queryFn: () => listStatuses(true),
  })
  const settingsQuery = useQuery({
    queryKey: ['validation-settings'],
    queryFn: getValidationSettings,
  })

  useEffect(() => {
    if (settingsQuery.data && draft === null) {
      setDraft(structuredClone(settingsQuery.data))
    }
  }, [settingsQuery.data, draft])

  const saveMutation = useMutation({
    mutationFn: saveValidationSettings,
    onSuccess: (data) => {
      setDraft(structuredClone(data))
      setError('')
      setSavedMessage('Правила ошибок сохранены.')
      queryClient.invalidateQueries({ queryKey: ['validation-settings'] })
      queryClient.invalidateQueries({ queryKey: ['deals'] })
      queryClient.invalidateQueries({ queryKey: ['deal-fields'] })
    },
    onError: (mutationError: unknown) => {
      setSavedMessage('')
      setError(getErrorMessage(mutationError))
    },
  })

  if (statusesQuery.isLoading || settingsQuery.isLoading || !draft) {
    return <p className="text-slate-600">Загрузка…</p>
  }
  if (statusesQuery.isError || settingsQuery.isError) {
    return (
      <p className="text-red-600">
        {getErrorMessage(statusesQuery.error ?? settingsQuery.error)}
      </p>
    )
  }

  const statuses = (statusesQuery.data ?? []).filter((status) => status.is_active)

  function effective(checkKey: string, statusId: number | null): boolean {
    if (statusId != null) {
      const override = draft!.by_status[String(statusId)]?.[checkKey]
      if (override !== undefined) return override
    }
    return draft!.checks[checkKey] ?? true
  }

  function hasOverride(checkKey: string, statusId: number): boolean {
    return draft!.by_status[String(statusId)]?.[checkKey] !== undefined
  }

  function toggleDefault(checkKey: string): void {
    setSavedMessage('')
    setDraft((prev) =>
      prev
        ? { ...prev, checks: { ...prev.checks, [checkKey]: !(prev.checks[checkKey] ?? true) } }
        : prev,
    )
  }

  function toggleStatus(statusId: number, checkKey: string): void {
    setSavedMessage('')
    const next = !effective(checkKey, statusId)
    setDraft((prev) => {
      if (!prev) return prev
      const byStatus = { ...prev.by_status }
      const overrides = { ...(byStatus[String(statusId)] ?? {}) }
      overrides[checkKey] = next
      byStatus[String(statusId)] = overrides
      return { ...prev, by_status: byStatus }
    })
  }

  function resetStatus(statusId: number): void {
    setSavedMessage('')
    setDraft((prev) => {
      if (!prev) return prev
      const byStatus = { ...prev.by_status }
      delete byStatus[String(statusId)]
      return { ...prev, by_status: byStatus }
    })
  }

  const groups: { key: 'format' | 'empty'; title: string }[] = [
    { key: 'format', title: 'Ошибки формата значений' },
    { key: 'empty', title: 'Не заполнены ключевые поля разделов' },
  ]

  return (
    <section className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold">Ошибки по статусам</h1>
        <p className="mt-1 max-w-3xl text-sm text-slate-600">
          Какие проверки считаются ошибками при работе системы: в карточке
          заказа (летающий список ошибок) и в списке заказов (бейдж
          «⚠ ошибки/вопросы»). Галочка в колонке статуса означает, что
          проверка на этом статусе включена; приглушённая галочка —
          наследуется от колонки «По умолчанию». Правила применяются сразу
          после сохранения.
        </p>
      </div>

      {error && (
        <p className="rounded border border-red-200 bg-red-50 p-3 text-sm text-red-700">
          {error}
        </p>
      )}
      {savedMessage && (
        <p className="rounded border border-emerald-200 bg-emerald-50 p-3 text-sm text-emerald-800">
          {savedMessage}
        </p>
      )}

      <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
        <table className="min-w-full border-collapse text-left text-sm">
          <thead>
            <tr className="border-b border-slate-200 bg-slate-50 text-slate-600">
              <th className="px-3 py-2 font-medium">Проверка</th>
              <th className="px-3 py-2 text-center font-medium">
                По умолчанию
                <span className="block text-[11px] font-normal text-slate-400">
                  все статусы
                </span>
              </th>
              {statuses.map((status) => {
                const hasOverrides =
                  Object.keys(draft.by_status[String(status.id)] ?? {}).length > 0
                return (
                  <th key={status.id} className="px-3 py-2 text-center font-medium">
                    <span className="inline-flex items-center gap-1.5">
                      <span
                        aria-hidden="true"
                        className="h-2 w-2 rounded-full"
                        style={{ backgroundColor: status.color }}
                      />
                      <span className="max-w-28 truncate" title={status.name}>
                        {status.name}
                      </span>
                    </span>
                    {hasOverrides && (
                      <button
                        type="button"
                        onClick={() => resetStatus(status.id)}
                        title="Сбросить переопределения этого статуса к глобальным"
                        className="block text-[11px] font-normal text-blue-600 hover:underline"
                      >
                        сбросить
                      </button>
                    )}
                  </th>
                )
              })}
            </tr>
          </thead>
          <tbody>
            {groups.map((group) => (
              <Fragment key={group.key}>
                <tr className="bg-slate-50">
                  <td
                    colSpan={2 + statuses.length}
                    className="px-3 py-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500"
                  >
                    {group.title}
                  </td>
                </tr>
                {VALIDATION_CHECKS.filter((check) => check.group === group.key).map(
                  (check) => (
                    <tr
                      key={check.key}
                      className="border-b border-slate-100 last:border-0"
                    >
                      <td className="px-3 py-2">
                        <span className="font-medium text-slate-800">
                          {check.label}
                        </span>
                        <span className="block text-xs text-slate-400">
                          {check.hint}
                        </span>
                      </td>
                      <td className="px-3 py-2 text-center">
                        <input
                          type="checkbox"
                          checked={draft.checks[check.key] ?? true}
                          onChange={() => toggleDefault(check.key)}
                          aria-label={`По умолчанию: ${check.label}`}
                          className="h-4 w-4 cursor-pointer accent-blue-600"
                        />
                      </td>
                      {statuses.map((status) => {
                        const inherited = !hasOverride(check.key, status.id)
                        return (
                          <td key={status.id} className="px-3 py-2 text-center">
                            <input
                              type="checkbox"
                              checked={effective(check.key, status.id)}
                              onChange={() => toggleStatus(status.id, check.key)}
                              aria-label={`${status.name}: ${check.label}`}
                              title={
                                inherited
                                  ? 'Наследуется от колонки «По умолчанию»'
                                  : 'Переопределение для этого статуса'
                              }
                              className={`h-4 w-4 cursor-pointer accent-blue-600 ${
                                inherited ? 'opacity-40' : ''
                              }`}
                            />
                          </td>
                        )
                      })}
                    </tr>
                  ),
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>

      <div className="flex items-center gap-3">
        <button
          type="button"
          disabled={saveMutation.isPending}
          onClick={() => saveMutation.mutate(draft)}
          className="rounded bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {saveMutation.isPending ? 'Сохраняем…' : 'Сохранить правила'}
        </button>
        <p className="text-xs text-slate-400">
          Приглушённые галочки в колонках статусов означают наследование
          от «По умолчанию»; клик по галочке создаёт переопределение.
        </p>
      </div>
    </section>
  )
}
