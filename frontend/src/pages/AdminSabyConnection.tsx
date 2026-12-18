import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { getErrorMessage } from '../api/client'
import {
  checkSabyConnection,
  getSabyConnectionStatus,
} from '../api/adminSaby'
import AnimatedDots from '../components/AnimatedDots'

// Админ-страница подключения организации к Saby: статус, источник ключей
// и кнопка проверки соединения. Сами ключи здесь не редактируются —
// они живут в saby/.saby.local.json или переменных окружения.
export default function AdminSabyConnection() {
  const [checkResult, setCheckResult] = useState<{
    ok: boolean
    message: string
  } | null>(null)

  const statusQuery = useQuery({
    queryKey: ['saby-connection'],
    queryFn: getSabyConnectionStatus,
  })

  const checkMutation = useMutation({
    mutationFn: checkSabyConnection,
    onSuccess: (data) => setCheckResult(data),
    onError: (error: unknown) =>
      setCheckResult({ ok: false, message: getErrorMessage(error) }),
  })

  const status = statusQuery.data
  const sourceLabel =
    status?.source === 'env'
      ? 'переменные окружения'
      : status?.source === 'file'
        ? 'файл ключей'
        : 'не настроены'

  return (
    <section className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold">Подключение Saby</h1>
        <p className="mt-1 max-w-3xl text-sm text-slate-600">
          Организация подключается к Saby (СБИС) по ключам приложения.
          Ключи берутся из переменных окружения или из файла{' '}
          <code>saby/.saby.local.json</code> рядом с клиентом Saby.
          Новые заявки из Saby импортируются кнопкой «Обновить из Saby»
          в списке заказов.
        </p>
      </div>

      {statusQuery.isLoading && <p className="text-slate-600">Загрузка…</p>}
      {statusQuery.isError && (
        <p className="text-red-600">{getErrorMessage(statusQuery.error)}</p>
      )}

      {status && (
        <div className="max-w-2xl space-y-4 rounded-lg border border-slate-200 bg-white p-5">
          <div className="flex items-center gap-3">
            <span className="text-sm font-medium text-slate-700">Статус:</span>
            {status.connected ? (
              <span className="rounded-full bg-emerald-100 px-2.5 py-1 text-xs font-bold text-emerald-800">
                Подключено
              </span>
            ) : (
              <span className="rounded-full bg-red-100 px-2.5 py-1 text-xs font-bold text-red-700">
                Не подключено
              </span>
            )}
          </div>

          <dl className="space-y-2 text-sm">
            <div className="flex gap-2">
              <dt className="w-44 shrink-0 text-slate-500">Источник ключей</dt>
              <dd className="font-medium text-slate-800">{sourceLabel}</dd>
            </div>
            <div className="flex gap-2">
              <dt className="w-44 shrink-0 text-slate-500">Файл ключей</dt>
              <dd className="text-slate-800">
                <code>{status.credentials_file}</code>{' '}
                {status.credentials_file_exists ? (
                  <span className="text-emerald-700">(есть на диске)</span>
                ) : (
                  <span className="text-slate-400">(отсутствует)</span>
                )}
              </dd>
            </div>
            <div className="flex gap-2">
              <dt className="w-44 shrink-0 text-slate-500">
                Переменные окружения
              </dt>
              <dd className="text-slate-700">
                {status.env_names.map((name) => (
                  <code key={name} className="mr-2">
                    {name}
                  </code>
                ))}
              </dd>
            </div>
          </dl>

          <div className="flex flex-wrap items-center gap-3 border-t border-slate-100 pt-4">
            <button
              type="button"
              disabled={checkMutation.isPending}
              onClick={() => checkMutation.mutate()}
              className="rounded bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {checkMutation.isPending ? (
                <>
                  ⏳ Проверяем соединение
                  <AnimatedDots />
                </>
              ) : (
                'Проверить соединение'
              )}
            </button>
            {checkResult && (
              <p
                role="status"
                className={`rounded-lg border px-3 py-2 text-sm ${
                  checkResult.ok
                    ? 'border-emerald-300 bg-emerald-50 text-emerald-800'
                    : 'border-red-300 bg-red-50 text-red-700'
                }`}
              >
                {checkResult.message}
              </p>
            )}
          </div>
        </div>
      )}
    </section>
  )
}
