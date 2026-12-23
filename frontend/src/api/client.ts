import axios, { type AxiosError, type InternalAxiosRequestConfig } from 'axios'

// Ключ токена в локальном хранилище браузера.
export const TOKEN_KEY = 'token'
// Ключ долгоживущего токена обновления (тихий перезаход без пароля).
export const REFRESH_TOKEN_KEY = 'refresh_token'

type RetriableConfig = InternalAxiosRequestConfig & { _retry?: boolean }

// Клиент запросов к backend через прокси Vite.
// Заголовок Content-Type не задаём вручную: axios сам выставит JSON для объектов
// и позволит браузеру указать boundary для загрузки файлов.
export const client = axios.create({
  baseURL: '/api',
})

export function setToken(token: string, refreshToken?: string | null): void {
  localStorage.setItem(TOKEN_KEY, token)
  if (refreshToken) {
    localStorage.setItem(REFRESH_TOKEN_KEY, refreshToken)
  }
}

export function removeToken(): void {
  localStorage.removeItem(TOKEN_KEY)
  localStorage.removeItem(REFRESH_TOKEN_KEY)
}

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY)
}

export function getRefreshToken(): string | null {
  return localStorage.getItem(REFRESH_TOKEN_KEY)
}

// Срок жизни access-токена из его payload (exp в секундах). Без токена/exp — false.
function tokenExpiresSoon(): boolean {
  const token = getToken()
  if (!token) return false
  const parts = token.split('.')
  if (parts.length !== 3) return false
  try {
    const base64 = parts[1].replace(/-/g, '+').replace(/_/g, '/')
    const payload = JSON.parse(atob(base64)) as { exp?: unknown }
    if (typeof payload.exp !== 'number') return false
    // Обновляем заранее (за минуту), чтобы запрос не успел получить 401.
    return payload.exp * 1000 <= Date.now() + 60_000
  } catch {
    return false
  }
}

function redirectToLogin(): void {
  if (window.location.pathname === '/login') return
  const next = `${window.location.pathname}${window.location.search}${window.location.hash}`
  const params = new URLSearchParams({ expired: '1', next })
  window.location.assign(`/login?${params.toString()}`)
}

// Один общий запрос обновления на все параллельные 401 (иначе каждый
// запрос дергал бы /auth/refresh сам и ротация токена ломалась бы).
let refreshPromise: Promise<string | null> | null = null

async function refreshAccessToken(): Promise<string | null> {
  const refreshToken = getRefreshToken()
  if (!refreshToken) return null
  if (!refreshPromise) {
    refreshPromise = axios
      .post<{ access_token: string; refresh_token?: string | null }>(
        '/api/auth/refresh',
        { refresh_token: refreshToken },
      )
      .then((response) => {
        setToken(response.data.access_token, response.data.refresh_token)
        return response.data.access_token
      })
      .catch(() => null)
      .finally(() => {
        refreshPromise = null
      })
  }
  return refreshPromise
}

// Тихий перезаход при возвращении к окну: если access-токен уже истёк или
// вот-вот истечёт, молча обновляем его по refresh-токену. Если и он негоден —
// отправляем на вход с возвратом на текущую страницу после входа.
export async function ensureFreshSession(): Promise<void> {
  if (!getToken() || window.location.pathname === '/login') return
  if (!tokenExpiresSoon()) return
  const token = await refreshAccessToken()
  if (!token) {
    removeToken()
    redirectToLogin()
  }
}

if (typeof window !== 'undefined') {
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') {
      void ensureFreshSession()
    }
  })
  window.addEventListener('focus', () => {
    void ensureFreshSession()
  })
}

// Прикладываем токен к каждому запросу.
client.interceptors.request.use((config: InternalAxiosRequestConfig) => {
  const token = localStorage.getItem(TOKEN_KEY)
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

// 401: сначала пытаемся тихо обновить токен и повторить запрос один раз.
// Если refresh не сработал (нет токена / истёк) — чистим сессию и ведём
// на вход с возвратом на эту же страницу. Исключение: сам запрос входа
// (неверный пароль) — просто показываем ошибку на странице входа.
client.interceptors.response.use(
  (response) => response,
  async (error: AxiosError) => {
    if (error.response?.status !== 401) {
      return Promise.reject(error)
    }
    const original = error.config as RetriableConfig | undefined
    const requestUrl = String(original?.url ?? '')
    const isAuthRequest =
      requestUrl.includes('/auth/login') || requestUrl.includes('/auth/refresh')
    if (!original || isAuthRequest || original._retry) {
      return Promise.reject(error)
    }
    original._retry = true
    const newToken = await refreshAccessToken()
    if (newToken) {
      original.headers.Authorization = `Bearer ${newToken}`
      return client(original)
    }
    removeToken()
    redirectToLogin()
    return Promise.reject(error)
  },
)

// Достать detail из ответа backend (строка или структурированный объект).
export function getErrorDetail(error: unknown): unknown {
  if (axios.isAxiosError(error)) {
    return error.response?.data?.detail
  }
  return undefined
}

// Достать понятный текст ошибки из ответа backend.
export function getErrorMessage(error: unknown): string {
  if (axios.isAxiosError(error)) {
    const detail = error.response?.data?.detail
    if (typeof detail === 'string') {
      return detail
    }
    if (detail && typeof detail === 'object') {
      const record = detail as Record<string, unknown>
      if (typeof record.message === 'string' && record.message) {
        return record.message
      }
      if (typeof record.detail === 'string') {
        return record.detail
      }
    }
    return error.message
  }
  return 'Неизвестная ошибка'
}
