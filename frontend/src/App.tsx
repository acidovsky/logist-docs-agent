import { useState } from 'react'
import { BrowserRouter, Link, Navigate, Route, Routes, useNavigate } from 'react-router-dom'
import { getToken, removeToken } from './api/client'
import ProtectedRoute from './components/ProtectedRoute'
import Login from './pages/Login'
import Register from './pages/Register'
import Deals from './pages/Deals'
import DealDetail from './pages/DealDetail'
import SabyDocuments from './pages/SabyDocuments'
import SabyStructure from './pages/SabyStructure'

// Выпадающий пункт меню «Дополнительно».
function MoreMenu() {
  const [open, setOpen] = useState(false)

  return (
    <div className="relative">
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        className="flex items-center gap-1 text-sm text-slate-600 hover:text-slate-900"
      >
        Дополнительно
        <span className={`transition-transform ${open ? 'rotate-180' : ''}`}>▾</span>
      </button>
      {open && (
        <>
          <button
            type="button"
            aria-label="Закрыть меню"
            onClick={() => setOpen(false)}
            className="fixed inset-0 z-10 cursor-default"
          />
          <div className="absolute left-0 top-full z-20 mt-2 w-52 overflow-hidden rounded-lg border border-slate-200 bg-white py-1 shadow-lg">
            <Link
              to="/saby"
              onClick={() => setOpen(false)}
              className="block px-4 py-2 text-sm text-slate-700 hover:bg-slate-50"
            >
              Документы Saby
            </Link>
            <Link
              to="/saby/structure"
              onClick={() => setOpen(false)}
              className="block px-4 py-2 text-sm text-slate-700 hover:bg-slate-50"
            >
              Структура Saby
            </Link>
          </div>
        </>
      )}
    </div>
  )
}

// Верхняя панель с навигацией и выходом из аккаунта.
function Navigation() {
  const navigate = useNavigate()
  const authenticated = Boolean(getToken())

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
            <Link to="/deals" className="text-sm text-slate-600 hover:text-slate-900">
              Сделки
            </Link>
            <MoreMenu />
            <button
              type="button"
              onClick={handleLogout}
              className="ml-auto text-sm text-slate-600 hover:text-slate-900"
            >
              Выйти
            </button>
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
              <Route path="/saby/structure" element={<SabyStructure />} />
            </Route>
          </Routes>
        </main>
      </div>
    </BrowserRouter>
  )
}

export default App
