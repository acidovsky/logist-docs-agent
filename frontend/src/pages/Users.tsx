import { useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { getErrorMessage } from '../api/client'
import { listRoles } from '../api/roles'
import { listUsers, updateUserProfile, updateUserRole } from '../api/users'
import {
  formatShortName,
  formatUploadedAt,
  formatUserName,
  type User,
} from '../api/types'

const inputClassName =
  'mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm outline-none focus:border-blue-500'

// Строка пользователя: роль меняется сразу, без отдельной кнопки сохранения.
function UserRow({
  user,
  roles,
  busy,
  onChangeRole,
  onEdit,
}: {
  user: User
  roles: { id: number; name: string; description: string }[]
  busy: boolean
  onChangeRole: (roleId: number) => void
  onEdit: () => void
}) {
  const fullName = formatUserName(user)
  return (
    <tr className={user.is_active ? undefined : 'opacity-60'}>
      <td className="px-3 py-2">
        <p className="font-medium">
          {fullName ? formatShortName(fullName) : user.email}
        </p>
        {fullName && <p className="text-xs text-slate-500">{user.email}</p>}
      </td>
      <td className="px-3 py-2 text-slate-700">{user.position || '—'}</td>
      <td className="px-3 py-2 text-slate-700">{user.phone || '—'}</td>
      <td className="px-3 py-2">
        <select
          value={user.role_id ?? ''}
          disabled={busy}
          onChange={(event) => onChangeRole(Number(event.target.value))}
          aria-label={`Роль пользователя ${user.email}`}
          className="rounded border border-slate-300 bg-white px-2 py-1 text-sm disabled:cursor-not-allowed disabled:bg-slate-50"
        >
          {user.role_id === null && <option value="">Без роли</option>}
          {roles.map((role) => (
            <option key={role.id} value={role.id}>
              {role.name}
            </option>
          ))}
        </select>
      </td>
      <td className="px-3 py-2 text-xs text-slate-500">{user.role}</td>
      <td className="px-3 py-2">
        {user.is_active ? (
          <span className="rounded bg-green-50 px-2 py-0.5 text-xs text-green-700">
            Активен
          </span>
        ) : (
          <span className="rounded bg-slate-100 px-2 py-0.5 text-xs text-slate-500">
            Отключён
          </span>
        )}
      </td>
      <td className="px-3 py-2 text-slate-600">
        {formatUploadedAt(user.created_at)}
      </td>
      <td className="px-3 py-2">
        <button
          type="button"
          onClick={onEdit}
          className="text-sm text-blue-600 hover:underline"
        >
          Изменить данные
        </button>
      </td>
    </tr>
  )
}

// Админ-страница пользователей и их ролей.
export default function Users() {
  const queryClient = useQueryClient()

  const usersQuery = useQuery({ queryKey: ['users'], queryFn: listUsers })
  const rolesQuery = useQuery({ queryKey: ['roles'], queryFn: () => listRoles() })

  const roleMutation = useMutation({
    mutationFn: ({ userId, roleId }: { userId: number; roleId: number }) =>
      updateUserRole(userId, roleId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['users'] })
    },
  })

  // Редактирование ФИО/должности/телефона выбранного пользователя.
  const [editingUserId, setEditingUserId] = useState<number | null>(null)
  const [lastName, setLastName] = useState('')
  const [firstName, setFirstName] = useState('')
  const [middleName, setMiddleName] = useState('')
  const [position, setPosition] = useState('')
  const [phone, setPhone] = useState('')

  const profileMutation = useMutation({
    mutationFn: (input: {
      userId: number
      last_name: string
      first_name: string
      middle_name: string
      position: string
      phone: string
    }) => updateUserProfile(input.userId, input),
    onSuccess: () => {
      setEditingUserId(null)
      queryClient.invalidateQueries({ queryKey: ['users'] })
      queryClient.invalidateQueries({ queryKey: ['assignable-users'] })
      queryClient.invalidateQueries({ queryKey: ['current-user'] })
    },
  })

  function startEdit(user: User): void {
    setEditingUserId(user.id)
    setLastName(user.last_name ?? '')
    setFirstName(user.first_name ?? '')
    setMiddleName(user.middle_name ?? '')
    setPosition(user.position ?? '')
    setPhone(user.phone ?? '')
  }

  function handleProfileSubmit(event: FormEvent<HTMLFormElement>): void {
    event.preventDefault()
    if (editingUserId === null) return
    profileMutation.mutate({
      userId: editingUserId,
      last_name: lastName.trim(),
      first_name: firstName.trim(),
      middle_name: middleName.trim(),
      position: position.trim(),
      phone: phone.trim(),
    })
  }

  const editingUser = (usersQuery.data ?? []).find(
    (user) => user.id === editingUserId,
  )

  const roles = rolesQuery.data ?? []

  return (
    <section className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold">Пользователи</h1>
        <p className="mt-1 text-sm text-slate-600">
          У каждого пользователя одна роль. Роль определяет доступ к заказам
          через матрицу «роль × статус» — она настраивается в разделе
          «Роли и доступ».
        </p>
      </div>

      {usersQuery.isLoading && <p className="text-slate-600">Загрузка…</p>}
      {usersQuery.isError && (
        <p className="text-red-600">{getErrorMessage(usersQuery.error)}</p>
      )}
      {rolesQuery.isError && (
        <p className="text-red-600">{getErrorMessage(rolesQuery.error)}</p>
      )}
      {roleMutation.isError && (
        <p className="rounded border border-red-200 bg-red-50 p-3 text-sm text-red-700">
          Не удалось сменить роль: {getErrorMessage(roleMutation.error)}
        </p>
      )}

      {profileMutation.isError && (
        <p className="rounded border border-red-200 bg-red-50 p-3 text-sm text-red-700">
          Не удалось сохранить данные пользователя:{' '}
          {getErrorMessage(profileMutation.error)}
        </p>
      )}

      {usersQuery.data && (
        <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="min-w-full border-collapse text-left text-sm">
            <thead>
              <tr className="border-b border-slate-200 text-slate-600">
                <th className="px-3 py-2 font-medium">Пользователь</th>
                <th className="px-3 py-2 font-medium">Должность</th>
                <th className="px-3 py-2 font-medium">Телефон</th>
                <th className="px-3 py-2 font-medium">Роль</th>
                <th className="px-3 py-2 font-medium">Код роли</th>
                <th className="px-3 py-2 font-medium">Статус</th>
                <th className="px-3 py-2 font-medium">Регистрация</th>
                <th className="px-3 py-2 font-medium">Действия</th>
              </tr>
            </thead>
            <tbody>
              {usersQuery.data.map((user) => (
                <UserRow
                  key={user.id}
                  user={user}
                  roles={roles}
                  busy={roleMutation.isPending}
                  onChangeRole={(roleId) =>
                    roleMutation.mutate({ userId: user.id, roleId })
                  }
                  onEdit={() => startEdit(user)}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}

      {editingUser && (
        <form
          onSubmit={handleProfileSubmit}
          className="rounded-lg border border-slate-200 bg-white p-4"
        >
          <h2 className="text-base font-semibold">
            Данные пользователя:{' '}
            <span className="font-normal text-slate-600">{editingUser.email}</span>
          </h2>
          <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-3">
            <label className="block text-sm text-slate-700">
              Фамилия
              <input
                type="text"
                value={lastName}
                onChange={(event) => setLastName(event.target.value)}
                className={inputClassName}
              />
            </label>
            <label className="block text-sm text-slate-700">
              Имя
              <input
                type="text"
                value={firstName}
                onChange={(event) => setFirstName(event.target.value)}
                className={inputClassName}
              />
            </label>
            <label className="block text-sm text-slate-700">
              Отчество
              <input
                type="text"
                value={middleName}
                onChange={(event) => setMiddleName(event.target.value)}
                className={inputClassName}
              />
            </label>
          </div>
          <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
            <label className="block text-sm text-slate-700">
              Должность
              <input
                type="text"
                value={position}
                onChange={(event) => setPosition(event.target.value)}
                className={inputClassName}
              />
            </label>
            <label className="block text-sm text-slate-700">
              Телефон
              <input
                type="tel"
                value={phone}
                onChange={(event) => setPhone(event.target.value)}
                className={inputClassName}
              />
            </label>
          </div>
          <div className="mt-4 flex gap-2">
            <button
              type="submit"
              disabled={profileMutation.isPending}
              className="rounded bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50"
            >
              {profileMutation.isPending ? 'Сохраняем…' : 'Сохранить'}
            </button>
            <button
              type="button"
              onClick={() => setEditingUserId(null)}
              className="rounded border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50"
            >
              Отмена
            </button>
          </div>
        </form>
      )}
    </section>
  )
}
