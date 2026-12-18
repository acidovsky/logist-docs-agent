import { useEffect, useMemo, useRef, useState } from 'react'
import { formatShortName, formatUserName, type AssignableUser } from '../api/types'

// Полнота профиля: сколько полей заполнено (фамилия, имя, отчество, должность).
// Реальные пользователи с заполненным профилем идут в начале списка,
// тестовые аккаунты (только фамилия или только email) — ниже.
export function profileCompleteness(
  user: Pick<AssignableUser, 'last_name' | 'first_name' | 'middle_name' | 'position'>,
): number {
  return [user.last_name, user.first_name, user.middle_name, user.position].filter(
    (part) => (part ?? '').trim().length > 0,
  ).length
}

// Подпись пользователя: «Фамилия И.О. · email», если имя есть, иначе email.
export function userOptionLabel(user: AssignableUser): string {
  const short = formatShortName(formatUserName(user))
  return short ? `${short} · ${user.email}` : user.email
}

export function sortAssignableUsers(users: AssignableUser[]): AssignableUser[] {
  return [...users].sort((a, b) => {
    const byFullness = profileCompleteness(b) - profileCompleteness(a)
    if (byFullness !== 0) return byFullness
    return userOptionLabel(a).localeCompare(userOptionLabel(b), 'ru')
  })
}

interface UserComboboxProps {
  users: AssignableUser[]
  value: number | null
  onChange: (userId: number | null) => void
  disabled?: boolean
  // Показывать ли пустой вариант «Не назначена» (в карточке заказа — да,
  // в форме создания менеджера по умолчанию сам создатель — нет).
  allowEmpty?: boolean
  placeholder?: string
  className?: string
  id?: string
}

// Поле выбора пользователя с вводом: печатаете — список фильтруется по
// фамилии, имени и email; отображается имя и email, а не только email.
export default function UserCombobox({
  users,
  value,
  onChange,
  disabled = false,
  allowEmpty = true,
  placeholder = 'Начните вводить имя или email…',
  className = '',
  id,
}: UserComboboxProps) {
  const sorted = useMemo(() => sortAssignableUsers(users), [users])
  const selected = sorted.find((user) => user.id === value) ?? null
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState(false)
  const focusedRef = useRef(false)
  // Печатал ли пользователь что-то в этом фокусе: просто клик в поле
  // и уход без ввода не должны снимать выбор.
  const editedRef = useRef(false)

  // Пока пользователь не печатает, в поле — подпись выбранного.
  useEffect(() => {
    if (!focusedRef.current) {
      setQuery(selected ? userOptionLabel(selected) : '')
    }
  }, [selected])

  const needle = query.trim().toLowerCase()
  const filtered = needle
    ? sorted.filter((user) =>
        [formatUserName(user), user.email, user.position ?? '']
          .join(' ')
          .toLowerCase()
          .includes(needle),
      )
    : sorted

  function select(userId: number | null): void {
    editedRef.current = false
    onChange(userId)
    const next = sorted.find((user) => user.id === userId) ?? null
    setQuery(next ? userOptionLabel(next) : '')
    setOpen(false)
  }

  return (
    <div className={`relative ${className}`}>
      <input
        id={id}
        type="text"
        role="combobox"
        aria-expanded={open}
        aria-controls={id ? `${id}-listbox` : undefined}
        autoComplete="off"
        disabled={disabled}
        value={query}
        placeholder={placeholder}
        onFocus={() => {
          focusedRef.current = true
          editedRef.current = false
          setOpen(true)
          // Сразу показываем весь список, а не только совпадения с подписью.
          setQuery('')
        }}
        onChange={(event) => {
          editedRef.current = true
          setQuery(event.target.value)
          setOpen(true)
        }}
        onBlur={() => {
          focusedRef.current = false
          setOpen(false)
          if (
            editedRef.current &&
            query.trim() === '' &&
            allowEmpty &&
            value !== null
          ) {
            onChange(null)
          } else {
            setQuery(selected ? userOptionLabel(selected) : '')
          }
        }}
        onKeyDown={(event) => {
          if (event.key === 'Escape') {
            setOpen(false)
            setQuery(selected ? userOptionLabel(selected) : '')
          }
        }}
        className="w-full rounded border border-slate-300 bg-white px-2 py-1 text-sm text-slate-900 focus:border-blue-500 focus:outline-none disabled:cursor-not-allowed disabled:bg-slate-50 disabled:text-slate-500"
      />
      {open && !disabled && (
        <ul
          id={id ? `${id}-listbox` : undefined}
          role="listbox"
          className="absolute left-0 top-full z-30 mt-1 max-h-64 w-max min-w-full max-w-[min(460px,92vw)] overflow-x-hidden overflow-y-auto rounded-lg border border-slate-300 bg-white py-1 shadow-lg"
        >
          {allowEmpty && (
            <li>
              <button
                type="button"
                role="option"
                aria-selected={value === null}
                onMouseDown={(event) => {
                  event.preventDefault()
                  select(null)
                }}
                className="block w-full truncate px-3 py-1.5 text-left text-sm text-slate-600 hover:bg-blue-50"
              >
                Не назначена
              </button>
            </li>
          )}
          {filtered.length === 0 && (
            <li className="truncate px-3 py-1.5 text-sm text-slate-500">
              Никто не найден по запросу «{query.trim()}»
            </li>
          )}
          {filtered.map((user) => (
            <li key={user.id}>
              <button
                type="button"
                role="option"
                aria-selected={user.id === value}
                onMouseDown={(event) => {
                  event.preventDefault()
                  select(user.id)
                }}
                className={`block w-full truncate px-3 py-1.5 text-left text-sm hover:bg-blue-50 ${
                  user.id === value
                    ? 'font-semibold text-blue-800'
                    : 'text-slate-800'
                }`}
              >
                {userOptionLabel(user)}
                {user.id === value ? ' ✓' : ''}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
