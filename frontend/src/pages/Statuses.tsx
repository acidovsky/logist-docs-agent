import { useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { getErrorMessage } from '../api/client'
import {
  createStatus,
  deleteStatus,
  listStatuses,
  updateStatus,
  type StatusUpdate,
} from '../api/statuses'
import type { Status } from '../api/types'

// Бейдж статуса с его цветом.
export function StatusBadge({ status }: { status: Status }) {
  return (
    <span
      className="inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-xs font-medium"
      style={{
        borderColor: status.color,
        backgroundColor: `${status.color}1a`,
        color: status.color,
      }}
    >
      <span
        className="h-2 w-2 rounded-full"
        style={{ backgroundColor: status.color }}
        aria-hidden="true"
      />
      {status.name}
    </span>
  )
}

// Строка статуса: имя, цвет и порядок редактируются локально до «Сохранить».
function StatusRow({
  status,
  busy,
  onSave,
  onDelete,
  onRestore,
}: {
  status: Status
  busy: boolean
  onSave: (input: StatusUpdate) => void
  onDelete: () => void
  onRestore: () => void
}) {
  const [name, setName] = useState(status.name)
  const [color, setColor] = useState(status.color)
  const [order, setOrder] = useState(String(status.sort_order))

  const isSystem = status.code !== null
  const parsedOrder = Number(order)
  const dirty =
    name.trim() !== status.name ||
    color !== status.color ||
    (Number.isFinite(parsedOrder) && parsedOrder !== status.sort_order)

  return (
    <tr className={status.is_active ? undefined : 'opacity-60'}>
      <td className="px-3 py-2">
        <input
          value={name}
          onChange={(event) => setName(event.target.value)}
          aria-label={`Название статуса ${status.name}`}
          className="w-full rounded border border-slate-300 px-2 py-1 text-sm"
        />
      </td>
      <td className="px-3 py-2 text-xs text-slate-500">
        {isSystem ? status.code : '—'}
      </td>
      <td className="px-3 py-2">
        <div className="flex items-center gap-2">
          <input
            type="color"
            value={color}
            onChange={(event) => setColor(event.target.value)}
            aria-label={`Цвет статуса ${status.name}`}
            className="h-8 w-10 cursor-pointer rounded border border-slate-300 bg-white p-0.5"
          />
          <span className="text-xs text-slate-500">{color}</span>
        </div>
      </td>
      <td className="px-3 py-2">
        <input
          type="number"
          value={order}
          onChange={(event) => setOrder(event.target.value)}
          aria-label={`Порядок статуса ${status.name}`}
          className="w-20 rounded border border-slate-300 px-2 py-1 text-sm"
        />
      </td>
      <td className="px-3 py-2">
        <StatusBadge status={status} />
      </td>
      <td className="px-3 py-2">
        <div className="flex flex-wrap justify-end gap-2">
          <button
            type="button"
            disabled={busy || !dirty || !name.trim()}
            onClick={() =>
              onSave({
                name: name.trim(),
                color,
                sort_order: Number.isFinite(parsedOrder)
                  ? parsedOrder
                  : status.sort_order,
              })
            }
            className="rounded border border-slate-300 px-2 py-1 text-xs text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40"
          >
            Сохранить
          </button>
          {!isSystem && status.is_active && (
            <button
              type="button"
              disabled={busy}
              onClick={onDelete}
              className="rounded border border-red-200 px-2 py-1 text-xs text-red-600 hover:bg-red-50 disabled:cursor-not-allowed disabled:opacity-40"
            >
              Удалить
            </button>
          )}
          {!isSystem && !status.is_active && (
            <button
              type="button"
              disabled={busy}
              onClick={onRestore}
              className="rounded border border-slate-300 px-2 py-1 text-xs text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40"
            >
              Вернуть
            </button>
          )}
        </div>
      </td>
    </tr>
  )
}

// Админ-страница справочника статусов сделок.
export default function Statuses() {
  const queryClient = useQueryClient()
  const [name, setName] = useState('')
  const [color, setColor] = useState('#64748b')
  const [order, setOrder] = useState('')
  const [error, setError] = useState('')

  const statusesQuery = useQuery({
    queryKey: ['statuses', 'all'],
    queryFn: () => listStatuses(true),
  })

  function refresh(): void {
    queryClient.invalidateQueries({ queryKey: ['statuses'] })
    queryClient.invalidateQueries({ queryKey: ['deals'] })
  }

  const createMutation = useMutation({
    mutationFn: createStatus,
    onSuccess: () => {
      setName('')
      setOrder('')
      setError('')
      refresh()
    },
    onError: (mutationError: unknown) => setError(getErrorMessage(mutationError)),
  })

  const updateMutation = useMutation({
    mutationFn: ({ id, input }: { id: number; input: StatusUpdate }) =>
      updateStatus(id, input),
    onSuccess: () => {
      setError('')
      refresh()
    },
    onError: (mutationError: unknown) => setError(getErrorMessage(mutationError)),
  })

  const deleteMutation = useMutation({
    mutationFn: deleteStatus,
    onSuccess: () => {
      setError('')
      refresh()
    },
    onError: (mutationError: unknown) => setError(getErrorMessage(mutationError)),
  })

  function handleCreate(event: FormEvent): void {
    event.preventDefault()
    if (!name.trim()) return
    const parsedOrder = order.trim() ? Number(order) : undefined
    createMutation.mutate({
      name: name.trim(),
      color,
      sort_order:
        parsedOrder !== undefined && Number.isFinite(parsedOrder)
          ? parsedOrder
          : undefined,
    })
  }

  function handleDelete(status: Status): void {
    const confirmed = window.confirm(
      `Удалить статус «${status.name}»? Он станет недоступен для выбора, сделки сохранят его.`,
    )
    if (confirmed) deleteMutation.mutate(status.id)
  }

  const busy =
    createMutation.isPending ||
    updateMutation.isPending ||
    deleteMutation.isPending

  return (
    <section className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold">Статусы сделок</h1>
        <p className="mt-1 text-sm text-slate-600">
          Статусы общие для всех сделок. Системные статусы «Открыта» и
          «Комплектная» удалить нельзя: на них завязан чек-лист.
        </p>
      </div>

      <form
        onSubmit={handleCreate}
        className="flex flex-wrap items-end gap-3 rounded-lg border border-slate-200 bg-white p-4"
      >
        <label className="flex flex-col gap-1 text-xs text-slate-600">
          Название
          <input
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder="Например, В работе"
            className="rounded border border-slate-300 px-2 py-1 text-sm text-slate-900"
          />
        </label>
        <label className="flex flex-col gap-1 text-xs text-slate-600">
          Цвет
          <input
            type="color"
            value={color}
            onChange={(event) => setColor(event.target.value)}
            className="h-8 w-12 cursor-pointer rounded border border-slate-300 bg-white p-0.5"
          />
        </label>
        <label className="flex flex-col gap-1 text-xs text-slate-600">
          Порядок
          <input
            type="number"
            value={order}
            onChange={(event) => setOrder(event.target.value)}
            placeholder="авто"
            className="w-24 rounded border border-slate-300 px-2 py-1 text-sm text-slate-900"
          />
        </label>
        <button
          type="submit"
          disabled={busy || !name.trim()}
          className="rounded bg-blue-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
        >
          Добавить статус
        </button>
      </form>

      {error && (
        <p className="rounded border border-red-200 bg-red-50 p-3 text-sm text-red-700">
          {error}
        </p>
      )}

      {statusesQuery.isLoading && <p className="text-slate-600">Загрузка…</p>}
      {statusesQuery.isError && (
        <p className="text-red-600">
          {getErrorMessage(statusesQuery.error)}
        </p>
      )}

      {statusesQuery.data && (
        <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="min-w-full border-collapse text-left text-sm">
            <thead>
              <tr className="border-b border-slate-200 text-slate-600">
                <th className="px-3 py-2 font-medium">Название</th>
                <th className="px-3 py-2 font-medium">Код</th>
                <th className="px-3 py-2 font-medium">Цвет</th>
                <th className="px-3 py-2 font-medium">Порядок</th>
                <th className="px-3 py-2 font-medium">Превью</th>
                <th className="px-3 py-2 text-right font-medium">Действия</th>
              </tr>
            </thead>
            <tbody>
              {statusesQuery.data.map((status) => (
                <StatusRow
                  key={`${status.id}-${status.name}-${status.color}-${status.sort_order}-${status.is_active}`}
                  status={status}
                  busy={busy}
                  onSave={(input) =>
                    updateMutation.mutate({ id: status.id, input })
                  }
                  onDelete={() => handleDelete(status)}
                  onRestore={() =>
                    updateMutation.mutate({
                      id: status.id,
                      input: { is_active: true },
                    })
                  }
                />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
