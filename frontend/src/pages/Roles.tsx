import { useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { getErrorMessage } from '../api/client'
import {
  createRole,
  deleteRole,
  getRoleAccess,
  listRoles,
  saveRoleAccess,
  updateRole,
  type RoleAccessItem,
  type RoleUpdate,
} from '../api/roles'
import { listStatuses } from '../api/statuses'
import type { Role, Status } from '../api/types'
import { StatusBadge } from './Statuses'

// Строка роли: название неизменяемо, описание и активность сохраняются кнопкой.
function RoleRow({
  role,
  selected,
  busy,
  onSelect,
  onSave,
  onDelete,
  onRestore,
}: {
  role: Role
  selected: boolean
  busy: boolean
  onSelect: () => void
  onSave: (input: RoleUpdate) => void
  onDelete: () => void
  onRestore: () => void
}) {
  const [description, setDescription] = useState(role.description)

  const dirty = description.trim() !== role.description

  return (
    <tr
      className={`cursor-pointer ${selected ? 'bg-blue-50' : undefined} ${
        role.is_active ? '' : 'opacity-60'
      }`}
      onClick={onSelect}
    >
      <td className="px-3 py-2">
        <div className="font-medium">{role.name}</div>
        <div className="mt-0.5 flex flex-wrap gap-1">
          {role.is_system && (
            <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] text-slate-600">
              системная
            </span>
          )}
          {!role.is_active && (
            <span className="rounded bg-amber-50 px-1.5 py-0.5 text-[11px] text-amber-700">
              отключена
            </span>
          )}
        </div>
      </td>
      <td className="px-3 py-2">
        <input
          value={description}
          onClick={(event) => event.stopPropagation()}
          onChange={(event) => setDescription(event.target.value)}
          placeholder="Описание роли"
          aria-label={`Описание роли ${role.name}`}
          className="w-full min-w-40 rounded border border-slate-300 px-2 py-1 text-sm"
        />
      </td>
      <td className="px-3 py-2">
        <div className="flex flex-wrap justify-end gap-2">
          <button
            type="button"
            disabled={busy || !dirty}
            onClick={(event) => {
              event.stopPropagation()
              onSave({ description: description.trim() })
            }}
            className="rounded border border-slate-300 px-2 py-1 text-xs text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40"
          >
            Сохранить
          </button>
          {!role.is_system && role.is_active && (
            <button
              type="button"
              disabled={busy}
              onClick={(event) => {
                event.stopPropagation()
                onDelete()
              }}
              className="rounded border border-red-200 px-2 py-1 text-xs text-red-600 hover:bg-red-50 disabled:cursor-not-allowed disabled:opacity-40"
            >
              Удалить
            </button>
          )}
          {!role.is_system && !role.is_active && (
            <button
              type="button"
              disabled={busy}
              onClick={(event) => {
                event.stopPropagation()
                onRestore()
              }}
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

// Матрица «роль × статус». Черновик живёт локально до сохранения.
function AccessMatrix({
  role,
  statuses,
}: {
  role: Role
  statuses: Status[]
}) {
  const queryClient = useQueryClient()
  const [draft, setDraft] = useState<RoleAccessItem[] | null>(null)
  const [error, setError] = useState('')

  const accessQuery = useQuery({
    queryKey: ['role-access', role.id],
    queryFn: () => getRoleAccess(role.id),
  })

  const items = draft ?? accessQuery.data ?? []
  const isAdmin = role.name === 'admin'
  const changed = draft !== null

  const saveMutation = useMutation({
    mutationFn: (rows: RoleAccessItem[]) => saveRoleAccess(role.id, rows),
    onSuccess: () => {
      setDraft(null)
      setError('')
      queryClient.invalidateQueries({ queryKey: ['role-access', role.id] })
      queryClient.invalidateQueries({ queryKey: ['roles'] })
      queryClient.invalidateQueries({ queryKey: ['deals'] })
    },
    onError: (mutationError: unknown) => setError(getErrorMessage(mutationError)),
  })

  function toggle(
    statusId: number,
    field: 'can_view' | 'can_edit',
    value: boolean,
  ): void {
    setDraft((previous) => {
      const base = previous ?? accessQuery.data ?? []
      return base.map((item) => {
        if (item.status_id !== statusId) return item
        if (field === 'can_edit') {
          // Редактирование подразумевает просмотр.
          return { ...item, can_edit: value, can_view: value ? true : item.can_view }
        }
        // Снятый просмотр автоматически снимает редактирование.
        return { ...item, can_view: value, can_edit: value ? item.can_edit : false }
      })
    })
  }

  function cell(statusId: number, field: 'can_view' | 'can_edit'): boolean {
    const item = items.find((row) => row.status_id === statusId)
    return item ? item[field] : false
  }

  const viewCount = items.filter((item) => item.can_view).length

  return (
    <div className="space-y-3 rounded-lg border border-slate-200 bg-white p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold">Доступ роли «{role.name}»</h2>
          <p className="mt-1 text-sm text-slate-600">
            Матрица дополняет права владельца и назначенного по заказу.
          </p>
        </div>
        <span className="rounded bg-slate-100 px-2 py-1 text-xs text-slate-600">
          статусов с просмотром: {viewCount} из {statuses.length}
        </span>
      </div>

      {isAdmin && (
        <p className="rounded border border-blue-200 bg-blue-50 p-3 text-sm text-blue-800">
          Администратор обходит матрицу и всегда видит и редактирует все заказы.
        </p>
      )}

      <div className="overflow-x-auto">
        <table className="min-w-full border-collapse text-left text-sm">
          <thead>
            <tr className="border-b border-slate-200 text-slate-600">
              <th className="px-3 py-2 font-medium">Статус</th>
              <th className="px-3 py-2 text-center font-medium">Просмотр</th>
              <th className="px-3 py-2 text-center font-medium">Редактирование</th>
            </tr>
          </thead>
          <tbody>
            {statuses.map((status) => (
              <tr
                key={status.id}
                className={`border-b border-slate-100 ${
                  status.is_active ? '' : 'opacity-60'
                }`}
              >
                <td className="px-3 py-2">
                  <div className="flex items-center gap-2">
                    <StatusBadge status={status} />
                    {!status.is_active && (
                      <span className="text-xs text-slate-500">неактивен</span>
                    )}
                  </div>
                </td>
                <td className="px-3 py-2 text-center">
                  <input
                    type="checkbox"
                    checked={cell(status.id, 'can_view')}
                    disabled={isAdmin || accessQuery.isLoading}
                    onChange={(event) =>
                      toggle(status.id, 'can_view', event.target.checked)
                    }
                    aria-label={`Просмотр сделок в статусе ${status.name}`}
                    className="h-4 w-4 cursor-pointer accent-blue-600 disabled:cursor-not-allowed"
                  />
                </td>
                <td className="px-3 py-2 text-center">
                  <input
                    type="checkbox"
                    checked={cell(status.id, 'can_edit')}
                    disabled={isAdmin || accessQuery.isLoading}
                    onChange={(event) =>
                      toggle(status.id, 'can_edit', event.target.checked)
                    }
                    aria-label={`Редактирование сделок в статусе ${status.name}`}
                    className="h-4 w-4 cursor-pointer accent-blue-600 disabled:cursor-not-allowed"
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {error && (
        <p className="rounded border border-red-200 bg-red-50 p-3 text-sm text-red-700">
          {error}
        </p>
      )}
      {accessQuery.isError && (
        <p className="text-red-600">{getErrorMessage(accessQuery.error)}</p>
      )}

      {!isAdmin && (
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={!changed || saveMutation.isPending}
            onClick={() => saveMutation.mutate(items)}
            className="rounded bg-blue-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
          >
            Сохранить матрицу
          </button>
          <button
            type="button"
            disabled={!changed || saveMutation.isPending}
            onClick={() => setDraft(null)}
            className="rounded border border-slate-300 px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40"
          >
            Отменить изменения
          </button>
        </div>
      )}
    </div>
  )
}

// Админ-страница ролей и матрицы доступа «роль × статус».
export default function Roles() {
  const queryClient = useQueryClient()
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [error, setError] = useState('')

  const rolesQuery = useQuery({
    queryKey: ['roles', 'all'],
    queryFn: () => listRoles(true),
  })
  const statusesQuery = useQuery({
    queryKey: ['statuses', 'all'],
    queryFn: () => listStatuses(true),
  })

  const roles = rolesQuery.data ?? []
  const statuses = [...(statusesQuery.data ?? [])].sort(
    (left, right) =>
      left.sort_order - right.sort_order || left.id - right.id,
  )
  const selectedRole =
    roles.find((role) => role.id === selectedId) ?? roles[0] ?? null

  function refreshRoles(): void {
    queryClient.invalidateQueries({ queryKey: ['roles'] })
    queryClient.invalidateQueries({ queryKey: ['users'] })
  }

  const createMutation = useMutation({
    mutationFn: createRole,
    onSuccess: () => {
      setName('')
      setDescription('')
      setError('')
      refreshRoles()
    },
    onError: (mutationError: unknown) => setError(getErrorMessage(mutationError)),
  })

  const updateMutation = useMutation({
    mutationFn: ({ id, input }: { id: number; input: RoleUpdate }) =>
      updateRole(id, input),
    onSuccess: () => {
      setError('')
      refreshRoles()
    },
    onError: (mutationError: unknown) => setError(getErrorMessage(mutationError)),
  })

  const deleteMutation = useMutation({
    mutationFn: deleteRole,
    onSuccess: () => {
      setError('')
      setSelectedId(null)
      refreshRoles()
    },
    onError: (mutationError: unknown) => setError(getErrorMessage(mutationError)),
  })

  function handleCreate(event: FormEvent): void {
    event.preventDefault()
    if (!name.trim()) return
    createMutation.mutate({
      name: name.trim(),
      description: description.trim(),
    })
  }

  function handleDelete(role: Role): void {
    const confirmed = window.confirm(
      `Удалить роль «${role.name}»? Это возможно, только если она не назначена пользователям.`,
    )
    if (confirmed) deleteMutation.mutate(role.id)
  }

  const busy =
    createMutation.isPending ||
    updateMutation.isPending ||
    deleteMutation.isPending

  return (
    <section className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold">Роли и доступ</h1>
        <p className="mt-1 text-sm text-slate-600">
          У каждого пользователя одна роль. Матрица «роль × статус» решает,
          какие заказы роль видит и какие может редактировать. Владелец и
          назначенный по заказу сохраняют доступ независимо от матрицы.
        </p>
      </div>

      <form
        onSubmit={handleCreate}
        className="flex flex-wrap items-end gap-3 rounded-lg border border-slate-200 bg-white p-4"
      >
        <label className="flex flex-col gap-1 text-xs text-slate-600">
          Название роли
          <input
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder="Например, dispatcher"
            className="rounded border border-slate-300 px-2 py-1 text-sm text-slate-900"
          />
        </label>
        <label className="flex flex-1 flex-col gap-1 text-xs text-slate-600">
          Описание
          <input
            value={description}
            onChange={(event) => setDescription(event.target.value)}
            placeholder="Например, диспетчер: видит заказы, меняет перевозки"
            className="w-full rounded border border-slate-300 px-2 py-1 text-sm text-slate-900"
          />
        </label>
        <button
          type="submit"
          disabled={busy || !name.trim()}
          className="rounded bg-blue-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
        >
          Добавить роль
        </button>
      </form>

      {error && (
        <p className="rounded border border-red-200 bg-red-50 p-3 text-sm text-red-700">
          {error}
        </p>
      )}

      {rolesQuery.isLoading && <p className="text-slate-600">Загрузка…</p>}
      {rolesQuery.isError && (
        <p className="text-red-600">{getErrorMessage(rolesQuery.error)}</p>
      )}
      {statusesQuery.isError && (
        <p className="text-red-600">{getErrorMessage(statusesQuery.error)}</p>
      )}

      <div className="grid gap-6 lg:grid-cols-2">
        {rolesQuery.data && (
          <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
            <table className="min-w-full border-collapse text-left text-sm">
              <thead>
                <tr className="border-b border-slate-200 text-slate-600">
                  <th className="px-3 py-2 font-medium">Роль</th>
                  <th className="px-3 py-2 font-medium">Описание</th>
                  <th className="px-3 py-2 text-right font-medium">Действия</th>
                </tr>
              </thead>
              <tbody>
                {roles.map((role) => (
                  <RoleRow
                    key={`${role.id}-${role.description}-${role.is_active}`}
                    role={role}
                    selected={selectedRole?.id === role.id}
                    busy={busy}
                    onSelect={() => setSelectedId(role.id)}
                    onSave={(input) =>
                      updateMutation.mutate({ id: role.id, input })
                    }
                    onDelete={() => handleDelete(role)}
                    onRestore={() =>
                      updateMutation.mutate({
                        id: role.id,
                        input: { is_active: true },
                      })
                    }
                  />
                ))}
              </tbody>
            </table>
          </div>
        )}

        {selectedRole && statusesQuery.data && (
          <AccessMatrix
            key={selectedRole.id}
            role={selectedRole}
            statuses={statuses}
          />
        )}
      </div>
    </section>
  )
}
