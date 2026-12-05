import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { getErrorMessage } from '../api/client'
import { listRoles } from '../api/roles'
import { listUsers, updateUserRole } from '../api/users'
import { formatUploadedAt, type User } from '../api/types'

// Строка пользователя: роль меняется сразу, без отдельной кнопки сохранения.
function UserRow({
  user,
  roles,
  busy,
  onChangeRole,
}: {
  user: User
  roles: { id: number; name: string; description: string }[]
  busy: boolean
  onChangeRole: (roleId: number) => void
}) {
  return (
    <tr className={user.is_active ? undefined : 'opacity-60'}>
      <td className="px-3 py-2 font-medium">{user.email}</td>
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

  const roles = rolesQuery.data ?? []

  return (
    <section className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold">Пользователи</h1>
        <p className="mt-1 text-sm text-slate-600">
          У каждого пользователя одна роль. Роль определяет доступ к сделкам
          через матрицу «роль × статус». Управление ролями и матрицей появится
          в следующем этапе.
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

      {usersQuery.data && (
        <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="min-w-full border-collapse text-left text-sm">
            <thead>
              <tr className="border-b border-slate-200 text-slate-600">
                <th className="px-3 py-2 font-medium">Почта</th>
                <th className="px-3 py-2 font-medium">Роль</th>
                <th className="px-3 py-2 font-medium">Код роли</th>
                <th className="px-3 py-2 font-medium">Статус</th>
                <th className="px-3 py-2 font-medium">Регистрация</th>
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
                />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
