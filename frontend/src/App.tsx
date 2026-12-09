import { useEffect, useRef, useState } from 'react'
import { BrowserRouter, Link, Navigate, NavLink, Outlet, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { getCurrentUser } from './api/auth'
import { getToken, removeToken } from './api/client'
import ProtectedRoute from './components/ProtectedRoute'
import AdminTestRun from './components/AdminTestRun'
import Login from './pages/Login'
import Register from './pages/Register'
import Deals from './pages/Deals'
import DealDetail from './pages/DealDetail'
import SabyDocuments from './pages/SabyDocuments'
import SabyDocumentPage from './pages/SabyDocumentPage'
import SabyStructure from './pages/SabyStructure'
import Roles from './pages/Roles'
import Statuses from './pages/Statuses'
import Users from './pages/Users'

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
            <MenuLink to="/deals">Сделки</MenuLink>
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
                {userQuery.data?.email ?? 'Профиль'}
                <span aria-hidden="true">▾</span>
              </button>
              {menuOpen && (
                <div
                  role="menu"
                  className="absolute right-0 z-20 mt-2 w-64 rounded-lg border border-slate-200 bg-white p-1 shadow-lg"
                >
                  <div className="border-b border-slate-100 px-3 py-2">
                    <p className="truncate text-sm font-medium text-slate-800">
                      {userQuery.data?.email ?? 'Пользователь'}
                    </p>
                    <p className="text-xs text-slate-500">
                      {userQuery.data?.role === 'admin'
                        ? 'Администратор'
                        : 'Пользователь'}
                    </p>
                  </div>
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
    </header>
  )
}

// Корневой компонент с маршрутами приложения.
function App() {
  return (
    <BrowserRouter>
      <div className="min-h-screen bg-slate-50 text-slate-900">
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
              </Route>
            </Route>
          </Routes>
        </main>
      </div>
    </BrowserRouter>
  )
}

export default App
