import { useEffect, useRef, useState } from 'react'
import { BrowserRouter, Link, Navigate, NavLink, Outlet, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { getCurrentUser } from './api/auth'
import { getErrorMessage, getToken, removeToken } from './api/client'
import {
  getMySettings,
  saveMySettings,
  type UiDensity,
  type UiTheme,
} from './api/settings'
import { formatUserName } from './api/types'
import ProtectedRoute from './components/ProtectedRoute'
import AdminTestRun from './components/AdminTestRun'
import Login from './pages/Login'
import Register from './pages/Register'
import Deals from './pages/Deals'
import DealDetail from './pages/DealDetail'
import SabyDocuments from './pages/SabyDocuments'
import SabyDocumentPage from './pages/SabyDocumentPage'
import SabyStructure from './pages/SabyStructure'
import AdminAutocomplete from './pages/AdminAutocomplete'
import AdminSabyConnection from './pages/AdminSabyConnection'
import AdminValidation from './pages/AdminValidation'
import Roles from './pages/Roles'
import Statuses from './pages/Statuses'
import Users from './pages/Users'

// Режимы плотности интерфейса из AZW Semantic Design System.
const UI_DENSITY_OPTIONS: {
  value: UiDensity
  label: string
  description: string
}[] = [
  {
    value: 'micro',
    label: 'Микро (Micro)',
    description: 'Самый плотный — больше данных на экране',
  },
  {
    value: 'compact',
    label: 'Компакт (Compact)',
    description: 'Плотный, заметно компактнее обычного',
  },
  {
    value: 'default',
    label: 'Обычный (Default)',
    description: 'Стандартный размер элементов',
  },
  {
    value: 'lead',
    label: 'Крупный (Lead)',
    description: 'Увеличенный интерфейс — удобнее нажимать',
  },
]

// Базовый размер шрифта корня для каждой плотности (Tailwind построен на rem).
const UI_DENSITY_FONT_PX: Record<UiDensity, string> = {
  micro: '13px',
  compact: '14.5px',
  default: '16px',
  lead: '18px',
}

function isUiDensity(value: unknown): value is UiDensity {
  return (
    value === 'micro' || value === 'compact' || value === 'default' || value === 'lead'
  )
}

// Темы оформления AZW: светлая и тёмная семантические палитры.
const UI_THEME_OPTIONS: {
  value: UiTheme
  label: string
  description: string
}[] = [
  {
    value: 'light',
    label: 'Светлая (Light)',
    description: 'Стандартная светлая поверхность',
  },
  {
    value: 'dark',
    label: 'Тёмная (Dark)',
    description: 'Тёмные поверхности, легче вечером',
  },
]

function isUiTheme(value: unknown): value is UiTheme {
  return value === 'light' || value === 'dark'
}

// Пункт верхнего меню с подсветкой активного раздела.
// extraActivePaths нужен, когда у раздела есть вложенные страницы с другим
// префиксом: «Документы Saby» должны оставаться активными в карточке документа.
function MenuLink({
  to,
  children,
  end = false,
  extraActivePaths = [],
}: {
  to: string
  children: string
  end?: boolean
  extraActivePaths?: string[]
}) {
  const { pathname } = useLocation()
  const extraActive = extraActivePaths.some(
    (path) => pathname === path || pathname.startsWith(`${path}/`),
  )
  return (
    <NavLink
      to={to}
      end={end}
      className={({ isActive }) =>
        isActive || extraActive
          ? 'text-sm font-medium text-blue-700'
          : 'text-sm text-slate-600 hover:text-slate-900'
      }
    >
      {children}
    </NavLink>
  )
}

// Пропускает только администраторов; остальных возвращает к сделкам.
function AdminRoute() {
  const userQuery = useQuery({
    queryKey: ['current-user'],
    queryFn: getCurrentUser,
    staleTime: 5 * 60 * 1000,
  })

  if (userQuery.isLoading) {
    return <p className="text-slate-600">Проверка прав…</p>
  }
  if (userQuery.data?.role !== 'admin') {
    return <Navigate to="/deals" replace />
  }
  return <Outlet />
}

// Верхняя панель с навигацией и выходом из аккаунта.
function Navigation() {
  const navigate = useNavigate()
  const { pathname } = useLocation()
  const authenticated = Boolean(getToken())
  const [menuOpen, setMenuOpen] = useState(false)
  const [adminOpen, setAdminOpen] = useState(false)
  const menuRef = useRef<HTMLDivElement>(null)
  const adminRef = useRef<HTMLDivElement>(null)
  const userQuery = useQuery({
    queryKey: ['current-user'],
    queryFn: getCurrentUser,
    enabled: authenticated,
    staleTime: 5 * 60 * 1000,
  })
  const queryClient = useQueryClient()
  const [uiSettingsOpen, setUiSettingsOpen] = useState(false)
  const settingsQuery = useQuery({
    queryKey: ['user-settings'],
    queryFn: getMySettings,
    enabled: authenticated,
    staleTime: Infinity,
  })
  const savedDensity = settingsQuery.data?.ui?.density
  const density: UiDensity = isUiDensity(savedDensity) ? savedDensity : 'default'
  const savedTheme = settingsQuery.data?.ui?.theme
  const theme: UiTheme = isUiTheme(savedTheme) ? savedTheme : 'light'

  // Плотность применяется масштабом базового шрифта: все размеры в rem
  // (Tailwind) пропорционально уменьшаются или увеличиваются. Тема и
  // плотность также выставляются data-атрибутами для семантических токенов.
  useEffect(() => {
    if (!authenticated) {
      document.documentElement.style.fontSize = ''
      delete document.documentElement.dataset.density
      delete document.documentElement.dataset.theme
      return
    }
    document.documentElement.style.fontSize = UI_DENSITY_FONT_PX[density]
    document.documentElement.dataset.density = density
    document.documentElement.dataset.theme = theme
    return () => {
      document.documentElement.style.fontSize = ''
      delete document.documentElement.dataset.density
      delete document.documentElement.dataset.theme
    }
  }, [authenticated, density, theme])

  const uiMutation = useMutation({
    mutationFn: (patch: { density?: UiDensity; theme?: UiTheme }) =>
      saveMySettings({
        ui: {
          density: patch.density ?? density,
          theme: patch.theme ?? theme,
        },
      }),
    onSuccess: (data) => queryClient.setQueryData(['user-settings'], data),
  })

  // Закрываем меню по клику вне него.
  useEffect(() => {
    if (!menuOpen) return
    function handlePointerDown(event: MouseEvent): void {
      if (menuRef.current && !menuRef.current.contains(event.target as Node)) {
        setMenuOpen(false)
      }
    }
    document.addEventListener('mousedown', handlePointerDown)
    return () => document.removeEventListener('mousedown', handlePointerDown)
  }, [menuOpen])

  // То же для выпадающего меню администратора.
  useEffect(() => {
    if (!adminOpen) return
    function handlePointerDown(event: MouseEvent): void {
      if (adminRef.current && !adminRef.current.contains(event.target as Node)) {
        setAdminOpen(false)
      }
    }
    document.addEventListener('mousedown', handlePointerDown)
    return () => document.removeEventListener('mousedown', handlePointerDown)
  }, [adminOpen])

  function handleLogout(): void {
    removeToken()
    navigate('/login')
  }

  return (
    <header className="border-b border-slate-200 bg-white">
      <nav className="mx-auto flex max-w-5xl items-center gap-4 px-4 py-3">
        <Link to="/deals" className="font-semibold text-slate-900">
          Logist Docs Agent
        </Link>
        {authenticated ? (
          <>
            <MenuLink to="/deals">Заказы</MenuLink>
            <MenuLink
              to="/saby"
              end
              extraActivePaths={['/saby/documents']}
            >
              Документы Saby
            </MenuLink>
            <MenuLink to="/saby/structure" end>
              Структура Saby
            </MenuLink>
            {userQuery.data?.role === 'admin' && (
              <div className="relative" ref={adminRef}>
                <button
                  type="button"
                  onClick={() => setAdminOpen((value) => !value)}
                  aria-expanded={adminOpen}
                  aria-haspopup="menu"
                  className={
                    pathname.startsWith('/admin')
                      ? 'flex items-center gap-1 text-sm font-medium text-blue-700'
                      : 'flex items-center gap-1 text-sm text-slate-600 hover:text-slate-900'
                  }
                >
                  Администрирование
                  <span aria-hidden="true">▾</span>
                </button>
                {adminOpen && (
                  <div
                    role="menu"
                    className="absolute left-0 z-20 mt-2 w-72 rounded-lg border border-slate-200 bg-white p-1 shadow-lg"
                  >
                    <NavLink
                      to="/admin/users"
                      role="menuitem"
                      onClick={() => setAdminOpen(false)}
                      className={({ isActive }) =>
                        `block rounded px-3 py-2 text-sm ${
                          isActive
                            ? 'bg-blue-50 font-medium text-blue-700'
                            : 'text-slate-700 hover:bg-slate-50'
                        }`
                      }
                    >
                      Пользователи
                    </NavLink>
                    <NavLink
                      to="/admin/roles"
                      role="menuitem"
                      onClick={() => setAdminOpen(false)}
                      className={({ isActive }) =>
                        `block rounded px-3 py-2 text-sm ${
                          isActive
                            ? 'bg-blue-50 font-medium text-blue-700'
                            : 'text-slate-700 hover:bg-slate-50'
                        }`
                      }
                    >
                      Роли и доступ
                    </NavLink>
                    <NavLink
                      to="/admin/statuses"
                      role="menuitem"
                      onClick={() => setAdminOpen(false)}
                      className={({ isActive }) =>
                        `block rounded px-3 py-2 text-sm ${
                          isActive
                            ? 'bg-blue-50 font-medium text-blue-700'
                            : 'text-slate-700 hover:bg-slate-50'
                        }`
                      }
                    >
                      Статусы
                    </NavLink>
                    <NavLink
                      to="/admin/validation"
                      role="menuitem"
                      onClick={() => setAdminOpen(false)}
                      className={({ isActive }) =>
                        `block rounded px-3 py-2 text-sm ${
                          isActive
                            ? 'bg-blue-50 font-medium text-blue-700'
                            : 'text-slate-700 hover:bg-slate-50'
                        }`
                      }
                    >
                      Ошибки по статусам
                    </NavLink>
                    <NavLink
                      to="/admin/autocomplete"
                      role="menuitem"
                      onClick={() => setAdminOpen(false)}
                      className={({ isActive }) =>
                        `block rounded px-3 py-2 text-sm ${
                          isActive
                            ? 'bg-blue-50 font-medium text-blue-700'
                            : 'text-slate-700 hover:bg-slate-50'
                        }`
                      }
                    >
                      Автозаполнение полей
                    </NavLink>
                    <NavLink
                      to="/admin/saby-connection"
                      role="menuitem"
                      onClick={() => setAdminOpen(false)}
                      className={({ isActive }) =>
                        `block rounded px-3 py-2 text-sm ${
                          isActive
                            ? 'bg-blue-50 font-medium text-blue-700'
                            : 'text-slate-700 hover:bg-slate-50'
                        }`
                      }
                    >
                      Подключение Saby
                    </NavLink>
                    <AdminTestRun />
                  </div>
                )}
              </div>
            )}
            <div className="relative ml-auto" ref={menuRef}>
              <button
                type="button"
                onClick={() => setMenuOpen((value) => !value)}
                aria-expanded={menuOpen}
                aria-haspopup="menu"
                className="flex items-center gap-1 text-sm text-slate-600 hover:text-slate-900"
              >
                {(userQuery.data && formatUserName(userQuery.data)) ||
                  userQuery.data?.email ||
                  'Профиль'}
                <span aria-hidden="true">▾</span>
              </button>
              {menuOpen && (
                <div
                  role="menu"
                  className="absolute right-0 z-20 mt-2 w-64 rounded-lg border border-slate-200 bg-white p-1 shadow-lg"
                >
                  <div className="border-b border-slate-100 px-3 py-2">
                    <p className="truncate text-sm font-medium text-slate-800">
                      {(userQuery.data && formatUserName(userQuery.data)) ||
                        userQuery.data?.email ||
                        'Пользователь'}
                    </p>
                    {userQuery.data?.email && formatUserName(userQuery.data) && (
                      <p className="truncate text-xs text-slate-500">
                        {userQuery.data.email}
                      </p>
                    )}
                    {userQuery.data?.position && (
                      <p className="truncate text-xs text-slate-500">
                        {userQuery.data.position}
                      </p>
                    )}
                    <p className="text-xs text-slate-500">
                      {userQuery.data?.role === 'admin'
                        ? 'Администратор'
                        : 'Пользователь'}
                    </p>
                  </div>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setUiSettingsOpen(true)
                      setMenuOpen(false)
                    }}
                    className="mt-1 w-full rounded px-3 py-2 text-left text-sm text-slate-700 hover:bg-slate-50"
                  >
                    Настройки интерфейса
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={handleLogout}
                    className="mt-1 w-full rounded px-3 py-2 text-left text-sm text-red-600 hover:bg-red-50"
                  >
                    Выйти
                  </button>
                </div>
              )}
            </div>
          </>
        ) : (
          <>
            <Link
              to="/login"
              className="ml-auto text-sm text-slate-600 hover:text-slate-900"
            >
              Вход
            </Link>
            <Link to="/register" className="text-sm text-slate-600 hover:text-slate-900">
              Регистрация
            </Link>
          </>
        )}
      </nav>
      {uiSettingsOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4"
          role="dialog"
          aria-modal="true"
          aria-label="Настройки интерфейса"
        >
          <div className="w-full max-w-md rounded-xl bg-white p-5 shadow-xl">
            <div className="flex items-start justify-between gap-3">
              <h2 className="text-lg font-semibold">Настройки интерфейса</h2>
              <button
                type="button"
                aria-label="Закрыть настройки"
                onClick={() => setUiSettingsOpen(false)}
                className="rounded px-2 text-lg leading-none text-slate-500 hover:bg-slate-100 hover:text-slate-800"
              >
                ×
              </button>
            </div>
            <p className="mt-1 text-sm text-slate-600">
              Плотность интерфейса по режимам AZW Semantic Design System.
              Настройка сохраняется в вашем профиле и применяется сразу —
              окно можно не закрывать и смотреть эффект.
            </p>
            <div
              role="radiogroup"
              aria-label="Плотность интерфейса"
              className="mt-4 space-y-2"
            >
              {UI_DENSITY_OPTIONS.map((option) => {
                const selected = density === option.value
                return (
                  <button
                    key={option.value}
                    type="button"
                    role="radio"
                    aria-checked={selected}
                    disabled={uiMutation.isPending}
                    onClick={() => uiMutation.mutate({ density: option.value })}
                    className={`flex w-full items-center justify-between gap-3 rounded-xl border-2 px-4 py-3 text-left transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
                      selected
                        ? 'border-blue-600 bg-blue-50 text-slate-800'
                        : 'border-slate-200 bg-white text-slate-700 hover:border-blue-300 hover:bg-blue-50/50'
                    }`}
                  >
                    <span>
                      <span className="block text-sm font-medium">
                        {option.label}
                      </span>
                      <span className="block text-xs text-slate-500">
                        {option.description}
                      </span>
                    </span>
                    {selected && <span aria-hidden="true">✓</span>}
                  </button>
                )
              })}
            </div>
            <div
              role="radiogroup"
              aria-label="Тема оформления"
              className="mt-4 grid grid-cols-2 gap-2"
            >
              {UI_THEME_OPTIONS.map((option) => {
                const selected = theme === option.value
                return (
                  <button
                    key={option.value}
                    type="button"
                    role="radio"
                    aria-checked={selected}
                    disabled={uiMutation.isPending}
                    onClick={() => uiMutation.mutate({ theme: option.value })}
                    className={`flex items-center justify-between gap-3 rounded-xl border-2 px-4 py-3 text-left transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
                      selected
                        ? 'border-blue-600 bg-blue-50 text-slate-800'
                        : 'border-slate-200 bg-white text-slate-700 hover:border-blue-300 hover:bg-blue-50/50'
                    }`}
                  >
                    <span>
                      <span className="block text-sm font-medium">
                        {option.label}
                      </span>
                      <span className="block text-xs text-slate-500">
                        {option.description}
                      </span>
                    </span>
                    {selected && <span aria-hidden="true">✓</span>}
                  </button>
                )
              })}
            </div>
            {uiMutation.isError && (
              <p className="mt-3 text-sm text-red-600">
                Не удалось сохранить настройку:{' '}
                {getErrorMessage(uiMutation.error)}
              </p>
            )}
            <button
              type="button"
              onClick={() => setUiSettingsOpen(false)}
              className="mt-4 w-full rounded-lg border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50"
            >
              Закрыть
            </button>
          </div>
        </div>
      )}
    </header>
  )
}

// Корневой компонент с маршрутами приложения.
function App() {
  return (
    <BrowserRouter>
      <div className="azw-scene min-h-screen text-slate-900">
        <Navigation />
        <main className="mx-auto max-w-5xl px-4 py-8">
          <Routes>
            <Route path="/" element={<Navigate to="/deals" replace />} />
            <Route path="/login" element={<Login />} />
            <Route path="/register" element={<Register />} />
            <Route element={<ProtectedRoute />}>
              <Route path="/deals" element={<Deals />} />
              <Route path="/deals/:dealId" element={<DealDetail />} />
              <Route path="/saby" element={<SabyDocuments />} />
              <Route path="/saby/documents/:documentId" element={<SabyDocumentPage />} />
              <Route path="/saby/structure" element={<SabyStructure />} />
              <Route element={<AdminRoute />}>
                <Route path="/admin/users" element={<Users />} />
                <Route path="/admin/roles" element={<Roles />} />
                <Route path="/admin/statuses" element={<Statuses />} />
                <Route path="/admin/validation" element={<AdminValidation />} />
                <Route path="/admin/autocomplete" element={<AdminAutocomplete />} />
                <Route
                  path="/admin/saby-connection"
                  element={<AdminSabyConnection />}
                />
              </Route>
            </Route>
          </Routes>
        </main>
      </div>
    </BrowserRouter>
  )
}

export default App
