import { Navigate, Outlet, useLocation } from 'react-router-dom'
import { getToken } from '../api/client'

// Пропускает только пользователей с токеном.
export default function ProtectedRoute() {
  const location = useLocation()
  if (!getToken()) {
    const next = `${location.pathname}${location.search}${location.hash}`
    return <Navigate to={`/login?next=${encodeURIComponent(next)}`} replace />
  }
  return <Outlet />
}
