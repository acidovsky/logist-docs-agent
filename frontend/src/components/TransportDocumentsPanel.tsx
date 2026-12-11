import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { getErrorMessage } from '../api/client'
import {
  correctTransportDocument,
  createRoutePoint,
  createTransportDocument,
  deleteRoutePoint,
  generateEtrn,
  getRoutePoints,
  getScenario,
  getTimelineEvents,
  getTransportDocuments,
  getTransportQr,
  sendTransportToSaby,
  TRANSPORT_DOC_LABELS,
  TRANSPORT_STATUS_LABELS,
  type TransportDocumentItem,
} from '../api/transport'
import { formatUploadedAt } from '../api/types'

interface TransportDocumentsPanelProps {
  dealId: number
  readOnly?: boolean
}

// Статус электронного документа цветным бейджем.
function statusBadge(status: string): string {
  if (status === 'sent_to_saby') {
    return 'rounded bg-emerald-100 px-2 py-0.5 text-xs font-medium text-emerald-800'
  }
  if (status === 'corrected') {
    return 'rounded bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-800'
  }
  return 'rounded bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700'
}

// Панель ЭТрН и транспортных документов: генерация из полей, отправка-заглушка
// в Saby, корректировка и QR (только полученный из Saby).
export default function TransportDocumentsPanel({
  dealId,
  readOnly = false,
}: TransportDocumentsPanelProps) {
  const queryClient = useQueryClient()
  const [pointKind, setPointKind] = useState<'load' | 'unload'>('unload')
  const [pointAddress, setPointAddress] = useState('')
  const [qrByDocument, setQrByDocument] = useState<
    Record<number, { url: string; message: string }>
  >({})
  const [error, setError] = useState('')

  const scenarioQuery = useQuery({
    queryKey: ['scenario', dealId],
    queryFn: () => getScenario(dealId),
  })
  const pointsQuery = useQuery({
    queryKey: ['route-points', dealId],
    queryFn: () => getRoutePoints(dealId),
  })
  const documentsQuery = useQuery({
    queryKey: ['transport-documents', dealId],
    queryFn: () => getTransportDocuments(dealId),
  })
  const timelineQuery = useQuery({
    queryKey: ['timeline-events', dealId],
    queryFn: () => getTimelineEvents(dealId),
  })

  function refresh(): void {
    queryClient.invalidateQueries({ queryKey: ['transport-documents', dealId] })
    queryClient.invalidateQueries({ queryKey: ['timeline-events', dealId] })
    queryClient.invalidateQueries({ queryKey: ['route-points', dealId] })
  }

  const createPointMutation = useMutation({
    mutationFn: () =>
      createRoutePoint(dealId, { kind: pointKind, address: pointAddress.trim() }),
    onSuccess: () => {
      setPointAddress('')
      setError('')
      refresh()
    },
    onError: (err: unknown) => setError(getErrorMessage(err)),
  })

  const deletePointMutation = useMutation({
    mutationFn: deleteRoutePoint,
    onSuccess: refresh,
    onError: (err: unknown) => setError(getErrorMessage(err)),
  })

  const createDocMutation = useMutation({
    mutationFn: (docType: string) => createTransportDocument(dealId, docType),
    onSuccess: () => {
      setError('')
      refresh()
    },
    onError: (err: unknown) => setError(getErrorMessage(err)),
  })

  const generateMutation = useMutation({
    mutationFn: () => generateEtrn(dealId),
    onSuccess: () => {
      setError('')
      refresh()
    },
    onError: (err: unknown) => setError(getErrorMessage(err)),
  })

  const sendMutation = useMutation({
    mutationFn: sendTransportToSaby,
    onSuccess: () => {
      setError('')
      refresh()
    },
    onError: (err: unknown) => setError(getErrorMessage(err)),
  })

  const correctMutation = useMutation({
    mutationFn: correctTransportDocument,
    onSuccess: () => {
      setError('')
      refresh()
    },
    onError: (err: unknown) => setError(getErrorMessage(err)),
  })

  async function handleQr(document: TransportDocumentItem): Promise<void> {
    setError('')
    try {
      const qr = await getTransportQr(document.id)
      setQrByDocument((prev) => ({
        ...prev,
        [document.id]: { url: qr.qr_url, message: qr.message },
      }))
    } catch (err: unknown) {
      setError(getErrorMessage(err))
    }
  }

  const requiredTypes = scenarioQuery.data?.required_types ?? []
  const documents = documentsQuery.data ?? []
  const points = pointsQuery.data ?? []
  const unloadCount = points.filter((point) => point.kind === 'unload').length
  const presentTypes = new Set(documents.map((doc) => doc.doc_type))
  const pointAddressById = new Map(
    points.map((point) => [point.id, point.address] as const),
  )

  function unloadLabel(document: TransportDocumentItem): string {
    if (document.route_point_id != null) {
      return pointAddressById.get(document.route_point_id) ?? ''
    }
    const value = document.payload?.unload_point
    return typeof value === 'string' ? value : ''
  }

  return (
    <section className="rounded-lg border border-slate-200 bg-white p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold">ЭТрН и транспортные документы</h2>
          <p className="mt-1 text-sm text-slate-600">
            ЭТрН создаётся из заполненных полей — отдельный на каждый пункт
            выгрузки. QR перевозчика формирует Saby и привязывает к ЭТрН;
            здесь мы его только показываем, если Saby прислал.
          </p>
        </div>
        {!readOnly && (
          <button
            type="button"
            disabled={generateMutation.isPending}
            onClick={() => generateMutation.mutate()}
            className="rounded bg-blue-600 px-3 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:bg-slate-300"
          >
            {generateMutation.isPending
              ? 'Создаём…'
              : `Сгенерировать ЭТрН${unloadCount > 0 ? ` (${unloadCount} выгрузок)` : ''}`}
          </button>
        )}
      </div>

      {requiredTypes.length > 0 && (
        <div className="mt-3 flex flex-wrap gap-1.5">
          {requiredTypes.map((type) => {
            const present = presentTypes.has(type)
            return (
              <span
                key={type}
                className={
                  present
                    ? 'rounded bg-emerald-50 px-2 py-1 text-xs font-medium text-emerald-800'
                    : 'rounded bg-amber-50 px-2 py-1 text-xs font-medium text-amber-800'
                }
              >
                {TRANSPORT_DOC_LABELS[type] ?? type}
                {present ? '' : ' — нет'}
              </span>
            )
          })}
        </div>
      )}

      {!readOnly && (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <span className="text-xs text-slate-600">Создать:</span>
          {['EZZ', 'PE', 'ER', 'DO', 'EPL']
            .filter((type) => requiredTypes.includes(type))
            .map((type) => (
              <button
                key={type}
                type="button"
                disabled={createDocMutation.isPending}
                onClick={() => createDocMutation.mutate(type)}
                className="rounded border border-slate-300 px-2 py-1 text-xs text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
              >
                + {TRANSPORT_DOC_LABELS[type] ?? type}
              </button>
            ))}
        </div>
      )}

      <details className="mt-4">
        <summary className="cursor-pointer text-sm font-medium text-slate-700">
          Пункты маршрута ({points.length})
        </summary>
        <div className="mt-2 space-y-1">
          {points.length === 0 && (
            <p className="text-sm text-slate-600">
              Пунктов пока нет — ЭТрН будет создан по полю «Точка выгрузки» из
              вкладки «Маршрут».
            </p>
          )}
          {points.map((point) => (
            <div
              key={point.id}
              className="flex items-center justify-between gap-3 rounded border border-slate-100 px-2 py-1 text-sm"
            >
              <span>
                <span className="font-medium text-slate-700">
                  {point.kind === 'unload' ? 'Выгрузка' : 'Загрузка'}:
                </span>{' '}
                {point.address || '—'}
              </span>
              {!readOnly && (
                <button
                  type="button"
                  onClick={() => deletePointMutation.mutate(point.id)}
                  className="text-xs text-red-600 hover:underline"
                >
                  Удалить
                </button>
              )}
            </div>
          ))}
        </div>
        {!readOnly && (
          <form
            className="mt-2 flex flex-wrap items-end gap-2"
            onSubmit={(event) => {
              event.preventDefault()
              if (pointAddress.trim()) createPointMutation.mutate()
            }}
          >
            <label className="flex flex-col gap-1 text-xs text-slate-600">
              Тип пункта
              <select
                value={pointKind}
                onChange={(event) =>
                  setPointKind(event.target.value as 'load' | 'unload')
                }
                className="rounded border border-slate-300 bg-white px-2 py-1 text-sm text-slate-900"
              >
                <option value="unload">Выгрузка</option>
                <option value="load">Загрузка</option>
              </select>
            </label>
            <label className="flex min-w-52 flex-1 flex-col gap-1 text-xs text-slate-600">
              Адрес
              <input
                value={pointAddress}
                onChange={(event) => setPointAddress(event.target.value)}
                placeholder="Город, улица…"
                className="rounded border border-slate-300 px-2 py-1 text-sm text-slate-900"
              />
            </label>
            <button
              type="submit"
              disabled={!pointAddress.trim() || createPointMutation.isPending}
              className="rounded border border-slate-300 px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
            >
              Добавить пункт
            </button>
          </form>
        )}
      </details>

      <div className="mt-4 space-y-2">
        {documentsQuery.isLoading && (
          <p className="text-sm text-slate-600">Загрузка документов…</p>
        )}
        {!documentsQuery.isLoading && documents.length === 0 && (
          <p className="text-sm text-slate-600">
            Транспортных документов пока нет. Сгенерируйте ЭТрН из полей выше.
          </p>
        )}
        {documents.map((document) => {
          const qr = qrByDocument[document.id]
          const unload = unloadLabel(document)
          return (
            <div
              key={document.id}
              className="rounded border border-slate-200 px-3 py-2"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-sm font-medium text-slate-800">
                    {TRANSPORT_DOC_LABELS[document.doc_type] ?? document.doc_type}
                  </span>
                  {document.number && (
                    <span className="text-xs text-slate-500">№ {document.number}</span>
                  )}
                  <span className={statusBadge(document.status)}>
                    {TRANSPORT_STATUS_LABELS[document.status] ?? document.status}
                  </span>
                  {unload && (
                    <span className="text-xs text-slate-500">Выгрузка: {unload}</span>
                  )}
                </div>
                <span className="text-xs text-slate-500">
                  {formatUploadedAt(document.created_at)}
                </span>
              </div>

              {(document.carrier_name || document.carrier_phone) && (
                <p className="mt-1 text-xs text-slate-600">
                  Перевозчик: {document.carrier_name}
                  {document.carrier_phone ? ` · ${document.carrier_phone}` : ''}
                </p>
              )}

              <div className="mt-2 flex flex-wrap gap-2">
                <button
                  type="button"
                  onClick={() => void handleQr(document)}
                  className="rounded border border-slate-300 px-2 py-1 text-xs text-slate-700 hover:bg-slate-50"
                >
                  QR из Saby
                </button>
                {!readOnly && document.status !== 'sent_to_saby' && (
                  <button
                    type="button"
                    disabled={sendMutation.isPending}
                    onClick={() => sendMutation.mutate(document.id)}
                    className="rounded bg-emerald-600 px-2 py-1 text-xs font-medium text-white hover:bg-emerald-700 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    Отправить в Saby
                  </button>
                )}
                {!readOnly && (
                  <button
                    type="button"
                    disabled={correctMutation.isPending}
                    onClick={() => correctMutation.mutate(document.id)}
                    className="rounded border border-amber-300 px-2 py-1 text-xs font-medium text-amber-800 hover:bg-amber-50 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    Создать корректировку
                  </button>
                )}
              </div>

              {qr && (
                <div className="mt-2">
                  {qr.url ? (
                    <img
                      src={qr.url}
                      alt="QR-код ЭТрН из Saby"
                      className="h-36 w-36 rounded border border-slate-200 bg-white object-contain"
                    />
                  ) : (
                    <p className="text-xs text-slate-500">{qr.message}</p>
                  )}
                </div>
              )}
            </div>
          )
        })}
      </div>

      {error && (
        <p className="mt-3 rounded bg-red-50 px-2 py-1 text-xs text-red-700">{error}</p>
      )}

      <details className="mt-4">
        <summary className="cursor-pointer text-sm font-medium text-slate-700">
          Последние события ({timelineQuery.data?.length ?? 0})
        </summary>
        <ul className="mt-2 space-y-1 text-sm text-slate-600">
          {(timelineQuery.data ?? []).map((event) => (
            <li key={event.id} className="flex flex-wrap gap-2">
              <span className="text-slate-400">
                {formatUploadedAt(event.occurred_at)}
              </span>
              <span className="font-medium text-slate-700">{event.title}</span>
              {event.description && <span>{event.description}</span>}
            </li>
          ))}
          {timelineQuery.data?.length === 0 && <li>Событий пока нет.</li>}
        </ul>
      </details>
    </section>
  )
}
