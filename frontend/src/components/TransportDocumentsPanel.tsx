import { Fragment, useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { getErrorDetail, getErrorMessage } from '../api/client'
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
  parseSabySendError,
  saveTransportDraft,
  sendTransportToSaby,
  syncDocumentsFromSaby,
  getSyncErrors,
  refreshTransportDocument,
  resolveSyncConflict,
  TRANSPORT_DOC_LABELS,
  TRANSPORT_STATUS_LABELS,
  type SabySendErrorInfo,
  type SendWarningItem,
  type SyncErrorItem,
  type TransportDocumentItem,
} from '../api/transport'
import { formatUploadedAt } from '../api/types'
import {
  sabyStateLabel,
  sabyStateTone,
  type SabyStateTone,
} from './saby/sabyDocumentState'
import JsonTree, { type JsonMark } from './JsonTree'

interface TransportDocumentsPanelProps {
  dealId: number
  readOnly?: boolean
  onOpenTab?: (tab: string) => void
}

const TONE_BADGE_CLASS: Record<SabyStateTone, string> = {
  hot: 'rounded bg-red-100 px-2 py-0.5 text-xs font-medium text-red-700',
  warm: 'rounded bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-800',
  progress: 'rounded bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-800',
  almost: 'rounded bg-emerald-100 px-2 py-0.5 text-xs font-medium text-emerald-800',
  done: 'rounded bg-emerald-100 px-2 py-0.5 text-xs font-medium text-emerald-800',
  neutral: 'rounded bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700',
}

function statusBadge(tone: SabyStateTone): string {
  return TONE_BADGE_CLASS[tone]
}

export function documentSabyState(doc: TransportDocumentItem): string {
  const explicit = (doc.saby_state ?? '').trim()
  if (explicit) return explicit
  const payload = doc.payload as Record<string, unknown> | undefined
  const saby = payload?.saby
  if (saby && typeof saby === 'object' && !Array.isArray(saby)) {
    const state = (saby as Record<string, unknown>).state
    if (typeof state === 'string') return state.trim()
  }
  return ''
}

// Ссылка на карточку документа в Saby (открывается в новой вкладке).
export function documentSabyLink(doc: TransportDocumentItem): string {
  const payload = doc.payload as Record<string, unknown> | undefined
  const draft = payload?.saby_draft
  if (draft && typeof draft === 'object' && !Array.isArray(draft)) {
    const link = (draft as Record<string, unknown>).link
    if (typeof link === 'string' && link.trim()) return link.trim()
  }
  const saby = payload?.saby
  if (saby && typeof saby === 'object' && !Array.isArray(saby)) {
    const link = (saby as Record<string, unknown>).link
    if (typeof link === 'string' && link.trim()) return link.trim()
  }
  if (doc.saby_doc_id) {
    return `https://online.sbis.ru/opendoc.html?guid=${encodeURIComponent(doc.saby_doc_id)}`
  }
  return ''
}

// Статус документа соответствует реальному состоянию в Saby, а не
// локальным «Создан/Отправлен». Без Saby ID документ — локальный черновик.
export function documentStatusLabel(doc: TransportDocumentItem): string {
  const state = documentSabyState(doc)
  if (state) return sabyStateLabel(state)
  if (doc.status === 'corrected') return TRANSPORT_STATUS_LABELS.corrected
  if (doc.status === 'sent_to_saby') {
    return doc.saby_doc_id ? 'Черновик' : TRANSPORT_STATUS_LABELS.sent_to_saby
  }
  if (doc.status === 'created') {
    return doc.saby_doc_id ? 'Черновик' : 'Черновик (не отправлен)'
  }
  return TRANSPORT_STATUS_LABELS[doc.status] ?? doc.status
}

export function documentStatusTone(doc: TransportDocumentItem): SabyStateTone {
  const state = documentSabyState(doc)
  if (state) return sabyStateTone(state)
  if (doc.status === 'corrected') return 'warm'
  if (doc.status === 'sent_to_saby') return doc.saby_doc_id ? 'hot' : 'done'
  if (doc.status === 'created') return doc.saby_doc_id ? 'hot' : 'neutral'
  return 'neutral'
}

// Черновик: реальный черновик Saby («Документ редактируется»/«Черновик»)
// либо локальный документ, ещё не принятый в Saby.
export function isDraftDocument(doc: TransportDocumentItem): boolean {
  const state = documentSabyState(doc)
  if (state) return /редактир|черновик/i.test(state)
  if (doc.status === 'created') return true
  if (doc.status === 'sent_to_saby' && doc.saby_doc_id) return true
  return false
}

function UnsyncedBadge({ doc }: { doc: TransportDocumentItem }) {
  if (!doc.saby_unsynced) return null
  return (
    <span
      className="ml-1 rounded bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-800"
      title="Изменения в заказе ещё не сохранены в черновике Saby — обновление идёт автоматически"
    >
      Не сохранено в Saby
    </span>
  )
}

// Длинный технический хвост сообщения (URL, JSON) прячем под спойлер:
// человеку читается суть, детали доступны по клику.
function TechnicalText({ text }: { text: string }) {
  const cutAt = [text.indexOf('http'), text.indexOf('{')].filter((i) => i > 0)
  const cut = cutAt.length > 0 ? Math.min(...cutAt) : -1
  if (cut <= 0) return <>{text}</>
  return (
    <>
      {text.slice(0, cut).trim()}{' '}
      <details className="inline">
        <summary className="inline cursor-pointer text-sm font-medium text-slate-600 underline decoration-dotted">
          техподробности
        </summary>
        <span className="mt-1 block break-all text-sm font-normal leading-snug opacity-90">
          {text.slice(cut)}
        </span>
      </details>
    </>
  )
}

// Человеческий текст синхронизации: без служебных фраз про ссылку
// (ссылка показывается отдельно кликабельной) и без «нажмите обновить»
// (статус подтягивается автоматически опросом раз в минуту).
function humanSyncText(text: string): string {
  return text
    .replace('(ссылка — в карточке документа)', '')
    .replace(/,?\s*затем нажмите «Обновить из Saby»\.?/gi, '')
    .replace(/\s+/g, ' ')
    .trim()
}

// Ключ ошибки синхронизации → путь в подготовленном JSON документа.
const SYNC_FIELD_PATH: Record<string, string> = {
  наименование: 'cargo.name',
  точка_загрузки: 'load_point',
  точка_выгрузки: 'unload_point',
  дата_погрузки: 'load_date',
  дата_выгрузки: 'unload_date',
  Водитель_фио: 'carrier_name',
  госномер: 'vehicle',
  стоимость_сумма_с_ндс: 'cost',
  стоимость_сумма_без_ндс: 'cost',
}

// Поля, которые подсвечиваем предупреждением у ЭТрН: отправку в Saby
// они не блокируют — запрос всё равно уходит в Saby.
const ETRN_REQUIRED_PATHS = [
  'carrier_name',
  'cargo.name',
  'load_point',
  'unload_point',
  'load_date',
  'unload_date',
  'vehicle',
  'cost',
]

function valueAtPath(root: unknown, path: string): unknown {
  let current = root
  for (const part of path.split('.')) {
    const match = /^([^[\]]+)(?:\[(\d+)\])?$/.exec(part)
    if (!match) return undefined
    if (current === null || typeof current !== 'object') return undefined
    current = (current as Record<string, unknown>)[match[1]]
    if (match[2] !== undefined) {
      if (!Array.isArray(current)) return undefined
      current = current[Number(match[2])]
    }
  }
  return current
}

function buildDocumentMarks(
  document: TransportDocumentItem,
  issues: SyncErrorItem[],
): Record<string, JsonMark> {
  const marks: Record<string, JsonMark> = {}
  for (const issue of issues) {
    if (
      issue.transport_document_id != null &&
      issue.transport_document_id !== document.id
    ) {
      continue
    }
    if (issue.field_key.startsWith('etrn_discrepancy:')) continue
    const path = SYNC_FIELD_PATH[issue.field_key] ?? issue.field_key
    marks[path] = {
      kind: issue.kind === 'warning' ? 'warning' : 'error',
      message: humanSyncText(issue.message),
    }
  }
  if (document.doc_type === 'ETRN') {
    for (const path of ETRN_REQUIRED_PATHS) {
      const value = valueAtPath(document.payload, path)
      if (
        (value === null || value === undefined || String(value).trim() === '') &&
        !marks[path]
      ) {
        marks[path] = { kind: 'warning', message: 'Не заполнено' }
      }
    }
  }
  return marks
}

// Панель ЭТрН и транспортных документов: генерация из полей, отправка
// в Saby, корректировка и QR (только полученный из Saby).
export default function TransportDocumentsPanel({
  dealId,
  readOnly = false,
  onOpenTab,
}: TransportDocumentsPanelProps) {
  const queryClient = useQueryClient()
  const [pointKind, setPointKind] = useState<'load' | 'unload'>('unload')
  const [pointAddress, setPointAddress] = useState('')
  const [qrByDocument, setQrByDocument] = useState<
    Record<number, { url: string; message: string }>
  >({})
  const [error, setError] = useState('')
  const [timelineFilter, setTimelineFilter] = useState<
    'all' | 'user' | 'docs'
  >('all')
  const [syncFeedback, setSyncFeedback] = useState('')
  // Сообщение после «Отправить в Saby» / «Сохранить» показываем рядом с
  // кнопками конкретного документа, а не внизу всей панели.
  const [sendFeedback, setSendFeedback] = useState<{
    text: string
    documentId: number
    kind?: 'success' | 'error'
  } | null>(null)
  // Результат отправки в Saby: предупреждения нашей проверки и ошибка Saby
  // показываются раздельно рядом с кнопкой отправки конкретного документа.
  const [sendResult, setSendResult] = useState<{
    warnings: SendWarningItem[]
    sabyError: SabySendErrorInfo | null
    documentId?: number
  } | null>(null)
  const [copiedDocId, setCopiedDocId] = useState<number | null>(null)
  // Летающий ярлычок синхронизации слева (как «Вопросы перед отправкой»):
  // свёрнут — значок с числом, раскрыт — единый блок со списком.
  const [syncOpen, setSyncOpen] = useState(false)
  const syncRef = useRef<HTMLDivElement>(null)
  // Документ, показанный в правом сайдбаре «Просмотр документа»:
  // раскрытый список его данных и полей заказа.
  const [drawerDocId, setDrawerDocId] = useState<number | null>(null)

  // Сайдбар просмотра закрывается по Esc.
  useEffect(() => {
    if (drawerDocId === null) return
    function onKeyDown(event: KeyboardEvent): void {
      if (event.key === 'Escape') setDrawerDocId(null)
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [drawerDocId])

  useEffect(() => {
    if (!syncOpen) return
    function onPointerDown(event: MouseEvent): void {
      if (syncRef.current && !syncRef.current.contains(event.target as Node)) {
        setSyncOpen(false)
      }
    }
    function onKeyDown(event: KeyboardEvent): void {
      if (event.key === 'Escape') setSyncOpen(false)
    }
    document.addEventListener('mousedown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('mousedown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [syncOpen])

  async function copySabyId(documentId: number, sabyId: string): Promise<void> {
    try {
      await navigator.clipboard.writeText(sabyId)
      setCopiedDocId(documentId)
      window.setTimeout(
        () => setCopiedDocId((prev) => (prev === documentId ? null : prev)),
        1500,
      )
    } catch {
      // Буфер обмена недоступен (незащищённый контекст) — ID просто виден текстом.
    }
  }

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
  const syncErrorsQuery = useQuery({
    queryKey: ['sync-errors', dealId],
    queryFn: () => getSyncErrors(dealId),
  })
  function refresh(): void {
    queryClient.invalidateQueries({ queryKey: ['transport-documents', dealId] })
    queryClient.invalidateQueries({ queryKey: ['timeline-events', dealId] })
    queryClient.invalidateQueries({ queryKey: ['route-points', dealId] })
    queryClient.invalidateQueries({ queryKey: ['sync-errors', dealId] })
    queryClient.invalidateQueries({ queryKey: ['etrn-reconciliation', dealId] })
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

  const syncMutation = useMutation({
    mutationFn: (types: string[]) => syncDocumentsFromSaby(dealId, types),
    onSuccess: (data, types) => {
      setError('')
      const labels = types
        .map((type) => TRANSPORT_DOC_LABELS[type] ?? type)
        .join(', ')
      setSyncFeedback(
        data.created > 0
          ? `${labels}: обновлено из Saby документов — ${data.created}`
          : data.found > 0
            ? `${labels}: документы найдены, но новых среди них нет (уже в заказе)`
            : `${labels}: документы по контрагентам этого заказа не найдены`,
      )
      refresh()
    },
    onError: (err: unknown) => {
      setSyncFeedback('')
      setError(getErrorMessage(err))
    },
  })

  // Источник нажатия ('header' | 'row' | 'point') нужен только для того,
  // чтобы индикатор показывался на нажатой кнопке, а не на всех сразу.
  const generateMutation = useMutation({
    mutationFn: (_source: string) => generateEtrn(dealId),
    onSuccess: () => {
      setError('')
      refresh()
    },
    onError: (err: unknown) => setError(getErrorMessage(err)),
  })

  const sendMutation = useMutation({
    mutationFn: sendTransportToSaby,
    onMutate: () => {
      setError('')
      setSendResult(null)
      setSyncFeedback('')
      setSendFeedback(null)
    },
    onSuccess: (data, documentId) => {
      setError('')
      const warnings = data.send_warnings ?? []
      const sabyMessage = (data.send_message || '').trim()
      setSendResult(
        warnings.length > 0
          ? { warnings, sabyError: null, documentId }
          : null,
      )
      setSendFeedback({
        text: sabyMessage
          ? `Saby: ${sabyMessage}`
          : 'Запрос в Saby отправлен (ответ Saby без текста).',
        documentId,
        kind: 'success',
      })
      refresh()
      queryClient.invalidateQueries({ queryKey: ['sync-errors', dealId] })
    },
    onError: (err: unknown, documentId) => {
      const parsed = parseSabySendError(getErrorDetail(err))
      if (parsed) {
        // Ошибка Saby показывается рядом с кнопкой отправки документа
        // вместе с предупреждениями нашей проверки.
        setError('')
        setSendFeedback(null)
        setSendResult({
          warnings: parsed.warnings,
          sabyError: parsed,
          documentId: parsed.documentId ?? documentId,
        })
        setSyncFeedback('')
        refresh()
      } else {
        setSendResult(null)
        setError('')
        setSendFeedback({
          text: getErrorMessage(err),
          documentId,
          kind: 'error',
        })
      }
      queryClient.invalidateQueries({ queryKey: ['sync-errors', dealId] })
    },
  })

  // Принудительное сохранение полей заказа в черновик Saby.
  const saveDraftMutation = useMutation({
    mutationFn: saveTransportDraft,
    onMutate: () => {
      setError('')
      setSendResult(null)
      setSyncFeedback('')
      setSendFeedback(null)
    },
    onSuccess: (data, documentId) => {
      setError('')
      const warnings = data.send_warnings ?? []
      setSendResult(
        warnings.length > 0
          ? { warnings, sabyError: null, documentId }
          : null,
      )
      setSendFeedback({
        text: data.send_message || 'Черновик сохранён в Saby.',
        documentId,
        kind: 'success',
      })
      refresh()
      queryClient.invalidateQueries({ queryKey: ['sync-errors', dealId] })
    },
    onError: (err: unknown, documentId) => {
      const parsed = parseSabySendError(getErrorDetail(err))
      if (parsed) {
        setError('')
        setSendFeedback(null)
        setSendResult({
          warnings: parsed.warnings,
          sabyError: parsed,
          documentId: parsed.documentId ?? documentId,
        })
        setSyncFeedback('')
        refresh()
      } else {
        setSendResult(null)
        setError('')
        setSendFeedback({
          text: getErrorMessage(err),
          documentId,
          kind: 'error',
        })
      }
      queryClient.invalidateQueries({ queryKey: ['sync-errors', dealId] })
    },
  })

  const correctMutation = useMutation({
    mutationFn: correctTransportDocument,
    onSuccess: () => {
      setError('')
      refresh()
    },
    onError: (err: unknown) => setError(getErrorMessage(err)),
  })

  // Обновление документа из Saby: свежий статус, ход подписания, QR.
  const refreshMutation = useMutation({
    mutationFn: refreshTransportDocument,
    onSuccess: (data) => {
      setError('')
      setSyncFeedback(
        `Обновлено: состояние «${data.state || data.status}», новых событий хода: ${data.new_events}` +
          (data.auto_moved_to
            ? '. Заказ автоматически переведён по событию перевозчика.'
            : ''),
      )
      refresh()
    },
    onError: (err: unknown) => setError(getErrorMessage(err)),
  })

  // Какой именно документ/тип обрабатывается сейчас: индикатор и
  // блокировка кнопки показываются только на нажатой кнопке, а не на всех.
  const savingDraftId = saveDraftMutation.isPending
    ? saveDraftMutation.variables
    : undefined
  const sendingId = sendMutation.isPending ? sendMutation.variables : undefined
  const syncingType = syncMutation.isPending
    ? syncMutation.variables?.[0]
    : undefined
  const creatingType = createDocMutation.isPending
    ? createDocMutation.variables
    : undefined
  const correctingId = correctMutation.isPending
    ? correctMutation.variables
    : undefined
  const refreshingId = refreshMutation.isPending
    ? refreshMutation.variables
    : undefined
  const generatingSource = generateMutation.isPending
    ? generateMutation.variables
    : undefined

  // Разрешение конфликта с Saby: оставить наше значение или принять из Saby.
  const resolveConflictMutation = useMutation({
    mutationFn: (input: { fieldKey: string; choice: 'keep' | 'saby' }) =>
      resolveSyncConflict(dealId, input.fieldKey, input.choice),
    onSuccess: (_data, variables) => {
      setError('')
      setSyncFeedback(
        variables.choice === 'saby'
          ? 'Конфликт разрешён: принято значение из Saby.'
          : 'Конфликт разрешён: оставлено наше значение.',
      )
      refresh()
      queryClient.invalidateQueries({ queryKey: ['deal-fields', dealId] })
      queryClient.invalidateQueries({ queryKey: ['deal', dealId] })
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

  // Один клик: открыть правую панель, а для ЭТрН сразу подтянуть QR из Saby.
  function openDocument(document: TransportDocumentItem): void {
    setDrawerDocId(document.id)
    if (
      document.doc_type === 'ETRN' &&
      !qrByDocument[document.id]
    ) {
      void handleQr(document)
    }
  }

  const requiredTypes = scenarioQuery.data?.required_types ?? []
  const documents = documentsQuery.data ?? []
  // Пока фоновая синхронизация не сохранила правки в черновик Saby,
  // перечитываем документы, чтобы бейдж «Не сохранено в Saby» исчез сам.
  const hasUnsyncedDrafts = documents.some((doc) => doc.saby_unsynced)
  useEffect(() => {
    if (!hasUnsyncedDrafts) return
    const timer = window.setInterval(() => {
      queryClient.invalidateQueries({ queryKey: ['transport-documents', dealId] })
      queryClient.invalidateQueries({ queryKey: ['sync-errors', dealId] })
      queryClient.invalidateQueries({ queryKey: ['etrn-reconciliation', dealId] })
    }, 2000)
    return () => window.clearInterval(timer)
  }, [hasUnsyncedDrafts, dealId, queryClient])
  // Документ в правой панели: подготовленный JSON + QR и пометки ошибок.
  const drawerDocument =
    documents.find((doc) => doc.id === drawerDocId) ?? null
  const drawerMarks = drawerDocument
    ? buildDocumentMarks(drawerDocument, syncErrorsQuery.data ?? [])
    : {}
  const drawerQr = drawerDocId != null ? qrByDocument[drawerDocId] : undefined
  // ПЭ/ЭР показываем только пока они входят в сценарий (экспедитор
  // или смешанная перевозка): снятие галочки убирает их из панели.
  const visibleDocuments = scenarioQuery.isSuccess
    ? documents.filter(
        (doc) =>
          !['PE', 'ER'].includes(doc.doc_type) ||
          requiredTypes.includes(doc.doc_type),
      )
    : documents
  const points = pointsQuery.data ?? []
  const unloadCount = points.filter((point) => point.kind === 'unload').length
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

  const sendSabyError = sendResult?.sabyError ?? null
  const sendErrorDoc =
    sendSabyError?.documentId != null
      ? documents.find((doc) => doc.id === sendSabyError.documentId)
      : undefined
  const sendErrorDocInfo = sendSabyError
    ? sendErrorDoc
      ? `${TRANSPORT_DOC_LABELS[sendErrorDoc.doc_type] ?? sendErrorDoc.doc_type} №${
          sendErrorDoc.number || '—'
        } (ID ${sendErrorDoc.id})`
      : [
          sendSabyError.docType
            ? TRANSPORT_DOC_LABELS[sendSabyError.docType] ?? sendSabyError.docType
            : '',
          sendSabyError.documentId != null
            ? `ID ${sendSabyError.documentId}`
            : '',
        ]
          .filter(Boolean)
          .join(' ')
    : ''
  const sendErrorFieldInfo = sendSabyError
    ? sendSabyError.fieldLabel || sendSabyError.fieldKey
    : ''

  // Одна строка синхронизации: ошибка — красная, предупреждение — янтарное.
  function renderSyncItem(syncError: SyncErrorItem) {
    const isWarning = syncError.kind === 'warning'
    const tabByField: Record<string, string> = {
      наименование: 'cargo',
      точка_загрузки: 'route',
      точка_выгрузки: 'route',
      Водитель_фио: 'drivers',
      госномер: 'vehicles',
      контрагент_инн: 'counterparties',
      контрагент_название: 'counterparties',
    }
    const discrepancy = syncError.field_key.startsWith('etrn_discrepancy:')
      ? (() => {
          const [, tabKey = '', fieldKey = ''] = syncError.field_key.split(':')
          return { tabKey, fieldKey }
        })()
      : null
    const tab = discrepancy?.tabKey || tabByField[syncError.field_key]
    const linkedDoc = syncError.transport_document_id
      ? documents.find((doc) => doc.id === syncError.transport_document_id)
      : undefined
    const draftInfo =
      linkedDoc?.payload?.saby_draft &&
      typeof linkedDoc.payload.saby_draft === 'object'
        ? (linkedDoc.payload.saby_draft as { link?: unknown })
        : null
    const draftLink =
      draftInfo && typeof draftInfo.link === 'string' ? draftInfo.link : ''
    return (
      <li
        key={syncError.id}
        className={`flex items-center gap-2 rounded-lg px-2 py-1.5 ${
          isWarning ? 'text-amber-800' : 'text-red-800'
        }`}
      >
        <button
          type="button"
          onClick={() => {
            if (tab && onOpenTab) {
              onOpenTab(tab)
              return
            }
            if (linkedDoc) {
              openDocument(linkedDoc)
              return
            }
            document
              .getElementById('transport-documents-panel')
              ?.scrollIntoView({ block: 'start' })
          }}
          title={
            draftLink
              ? `Подробности: ${draftLink}`
              : humanSyncText(syncError.message)
          }
          className="min-w-0 flex-1 text-left"
        >
          <span className="block break-words text-xs font-semibold">
            {discrepancy
              ? `Расхождение с ЭТрН · ${discrepancy.fieldKey}`
              : `${TRANSPORT_DOC_LABELS[syncError.doc_type] ?? syncError.doc_type} · ${syncError.field_key}`}
          </span>
          <span className="block break-words text-[11px] opacity-80">
            {humanSyncText(syncError.message)}
          </span>
        </button>
        {syncError.doc_type === 'EZZ' &&
          syncError.field_key.startsWith('контрагент_') &&
          !readOnly && (
            <span className="flex shrink-0 gap-1.5">
              <button
                type="button"
                disabled={resolveConflictMutation.isPending}
                onClick={() =>
                  resolveConflictMutation.mutate({
                    fieldKey: syncError.field_key,
                    choice: 'keep',
                  })
                }
                className="rounded-full border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
              >
                Оставить наше
              </button>
              <button
                type="button"
                disabled={resolveConflictMutation.isPending}
                onClick={() =>
                  resolveConflictMutation.mutate({
                    fieldKey: syncError.field_key,
                    choice: 'saby',
                  })
                }
                className="rounded-full bg-blue-600 px-2.5 py-1 text-xs font-semibold text-white hover:bg-blue-700 disabled:opacity-50"
              >
                Принять из Saby
              </button>
            </span>
          )}
      </li>
    )
  }

  return (
    <section
      id="transport-documents-panel"
      className="azw-widget scroll-mt-4 rounded-lg border border-slate-200 bg-white p-6"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold">ЭТрН и транспортные документы</h2>
        </div>
        {!readOnly &&
          (() => {
            const etrnDocs = visibleDocuments.filter(
              (doc) => doc.doc_type === 'ETRN',
            )
            const missingEtrn =
              unloadCount > 0 ? Math.max(0, unloadCount - etrnDocs.length) : 0
            const shouldShow = etrnDocs.length === 0 || missingEtrn > 0
            if (!shouldShow) return null
            const label =
              missingEtrn > 0
                ? `Сгенерировать ЭТрН (${missingEtrn} выгруз.)`
                : 'Сгенерировать ЭТрН'
            return (
              <button
                type="button"
                disabled={generatingSource === 'header'}
                onClick={() => generateMutation.mutate('header')}
                className="rounded bg-blue-600 px-3 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:bg-slate-300"
              >
                {generatingSource === 'header' ? 'Создаём…' : label}
              </button>
            )
          })()}
      </div>

      <div className="mt-4 overflow-hidden rounded-xl border-2 border-slate-200">
        <table className="w-full max-w-full border-collapse text-left text-sm">
          <thead>
            <tr className="border-b border-slate-200 bg-slate-50 text-slate-600">
              <th className="px-3 py-2 font-medium">Тип документа</th>
              <th className="px-3 py-2 font-medium">Состояние</th>
              <th className="px-3 py-2 font-medium">№ и дата</th>
              <th className="px-3 py-2 text-left font-medium">Действия</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {requiredTypes.length === 0 && (
              <tr>
                <td colSpan={4} className="px-3 py-3 text-slate-500">
                  {scenarioQuery.isLoading || documentsQuery.isLoading
                    ? 'Загрузка…'
                    : 'Нет требуемых типов для сценария'}
                </td>
              </tr>
            )}
            {requiredTypes.map((type) => {
              const docsOfType = visibleDocuments.filter(
                (doc) => doc.doc_type === type,
              )
              const latest = docsOfType[docsOfType.length - 1]
              return (
                <Fragment key={type}>
                  <tr className="align-top">
                    <td className="max-w-72 px-3 py-2.5 font-medium text-slate-800">
                      {TRANSPORT_DOC_LABELS[type] ?? type}
                      {docsOfType.length > 0 && (
                        <span className="mt-1.5 flex max-w-full flex-wrap gap-1.5">
                          {docsOfType.map((doc) => {
                            const docUnload =
                              doc.doc_type === 'ETRN' ? unloadLabel(doc) : ''
                            return (
                              <button
                                key={doc.id}
                                type="button"
                                title={
                                  doc.saby_unsynced
                                    ? 'Открыть документ справа · есть изменения, не сохранённые в Saby'
                                    : 'Открыть документ справа'
                                }
                                onClick={() => openDocument(doc)}
                                className="min-h-9 max-w-full rounded-lg border-2 border-blue-300 bg-blue-50 px-2.5 py-1.5 text-left text-xs font-semibold text-blue-800 shadow-sm transition-colors hover:border-blue-600 hover:bg-blue-600 hover:text-white"
                              >
                                №{doc.number || `doc-${doc.id}`}
                                {docUnload ? ` · ${docUnload}` : ''}
                                {doc.saby_unsynced && (
                                  <span
                                    aria-label="Не сохранено в Saby"
                                    className="ml-1 inline-block h-2 w-2 rounded-full bg-amber-500 align-middle"
                                  />
                                )}
                              </button>
                            )
                          })}
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-2.5">
                      {latest ? (
                        <span className="flex flex-wrap items-center gap-1">
                          <span className={statusBadge(documentStatusTone(latest))}>
                            {documentStatusLabel(latest)}
                            {docsOfType.length > 1
                              ? ` · ${docsOfType.length} шт.`
                              : ''}
                          </span>
                          <UnsyncedBadge doc={latest} />
                        </span>
                      ) : (
                        <span className="rounded bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-800">
                          — нет
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-2.5 text-slate-600">
                      {latest ? (
                        <span>
                          № {latest.number || '—'} ·{' '}
                          {formatUploadedAt(latest.created_at)}
                        </span>
                      ) : (
                        '—'
                      )}
                    </td>
                    <td className="px-3 py-2.5">
                      <div className="flex flex-wrap justify-start gap-1.5">
                        {latest && documentSabyLink(latest) && (
                          <a
                            href={documentSabyLink(latest)}
                            target="_blank"
                            rel="noopener noreferrer"
                            title="Открыть документ в Saby в новой вкладке"
                            className="inline-flex min-h-9 items-center rounded-lg border-2 border-sky-400 bg-sky-50 px-3 py-1.5 text-xs font-semibold text-sky-800 shadow-sm transition-colors hover:bg-sky-100"
                          >
                            Ссылка
                          </a>
                        )}
                        {!readOnly &&
                          type === 'ETRN' &&
                          (() => {
                            const etrnDocs = visibleDocuments.filter(
                              (doc) => doc.doc_type === 'ETRN',
                            )
                            const missingEtrn =
                              unloadCount > 0
                                ? Math.max(0, unloadCount - etrnDocs.length)
                                : 0
                            return etrnDocs.length === 0 || missingEtrn > 0
                          })() && (
                          <button
                            type="button"
                            disabled={generatingSource === 'row'}
                            onClick={() => generateMutation.mutate('row')}
                            className="min-h-9 rounded-lg bg-blue-600 px-3 py-1.5 text-xs font-semibold text-white shadow-sm transition-colors hover:bg-blue-700 disabled:opacity-50"
                          >
                            {generatingSource === 'row'
                              ? 'Создаём…'
                              : 'Сгенерировать'}
                          </button>
                        )}
                        {/* Уже созданный документ (например, заказ-заявка) не предлагаем создавать второй раз. */}
                        {!readOnly && type !== 'ETRN' && !latest && (
                          <button
                            type="button"
                            disabled={creatingType === type}
                            onClick={() => createDocMutation.mutate(type)}
                            className="min-h-9 rounded-lg border-2 border-blue-400 bg-blue-50 px-3 py-1.5 text-xs font-semibold text-blue-800 shadow-sm transition-colors hover:bg-blue-100 disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            + Создать
                          </button>
                        )}
                        {!readOnly && type !== 'DO' && (
                          <button
                            type="button"
                            disabled={syncingType === type}
                            onClick={() => syncMutation.mutate([type])}
                            title="Загрузить из Saby: подтянуть документы контрагентов сделки"
                            className="min-h-9 rounded-lg border-2 border-indigo-400 bg-indigo-50 px-3 py-1.5 text-xs font-semibold text-indigo-800 shadow-sm transition-colors hover:bg-indigo-100 disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            {syncingType === type ? '⏳ Загружаем' : 'Загрузить'}
                          </button>
                        )}
                        {latest && type === 'ETRN' && (
                          <button
                            type="button"
                            onClick={() => openDocument(latest)}
                            className="min-h-9 rounded-lg border-2 border-slate-400 bg-white px-3 py-1.5 text-xs font-semibold text-slate-800 shadow-sm transition-colors hover:bg-slate-100"
                          >
                            QR из Saby
                          </button>
                        )}
                        {/* Если документ уже существует в Saby (черновик или
                            дальше), повторно «Отправить в Saby» не нужно —
                            для черновика остаётся только «Сохранить». */}
                        {latest &&
                          !readOnly &&
                          latest.status !== 'sent_to_saby' &&
                          !latest.saby_doc_id && (
                          <button
                            type="button"
                            disabled={sendingId === latest.id}
                            onClick={() => sendMutation.mutate(latest.id)}
                            className="min-h-9 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white shadow-sm transition-colors hover:bg-emerald-700 disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            Отправить в Saby
                          </button>
                        )}
                        {latest &&
                          !readOnly &&
                          latest.saby_doc_id &&
                          isDraftDocument(latest) && (
                          <button
                            type="button"
                            disabled={savingDraftId === latest.id}
                            onClick={() => saveDraftMutation.mutate(latest.id)}
                            title="Сохранить текущие поля заказа в черновик Saby"
                            className="min-h-9 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white shadow-sm transition-colors hover:bg-emerald-700 disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            {savingDraftId === latest.id ? '⏳ Сохраняем' : 'Сохранить'}
                          </button>
                        )}
                        {/* Корректировка в Saby API предусмотрена только для ЭТрН
                            (действие «Изменение»); для ПЭ/ЭР/путевого/договора — нет. */}
                        {latest &&
                          !readOnly &&
                          type === 'ETRN' &&
                          !isDraftDocument(latest) && (
                          <button
                            type="button"
                            disabled={correctingId === latest.id}
                            onClick={() => correctMutation.mutate(latest.id)}
                            className="min-h-9 rounded-lg border-2 border-amber-400 bg-amber-50 px-3 py-1.5 text-xs font-semibold text-amber-800 shadow-sm transition-colors hover:bg-amber-100 disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            Создать корректировку
                          </button>
                        )}
                        {latest && (
                          <button
                            type="button"
                            onClick={() => openDocument(latest)}
                            className="min-h-9 rounded-lg border-2 border-blue-500 bg-blue-50 px-3 py-1.5 text-xs font-semibold text-blue-800 shadow-sm transition-colors hover:bg-blue-100"
                          >
                            Просмотреть JSON
                          </button>
                        )}
                      </div>
                      {latest && sendFeedback?.documentId === latest.id && (
                        <p
                          role={sendFeedback.kind === 'error' ? 'alert' : 'status'}
                          className={`mt-2 max-w-md rounded-lg border px-2.5 py-1.5 text-xs font-medium leading-snug ${
                            sendFeedback.kind === 'error'
                              ? 'border-red-300 bg-red-50 text-red-800'
                              : 'border-emerald-300 bg-emerald-50 text-emerald-800'
                          }`}
                        >
                          {sendFeedback.text}
                        </p>
                      )}
                      {latest && sendResult?.documentId === latest.id && (
                        <div className="mt-2 max-w-md space-y-2" aria-live="polite">
                          {sendResult.warnings.length > 0 && (
                            <div
                              role="status"
                              className="rounded-lg border-2 border-amber-500 bg-amber-100 px-3 py-2 text-xs font-medium text-amber-950 shadow-sm"
                            >
                              <p className="font-semibold text-amber-950">
                                ⚠ Предупреждения нашей проверки (отправку не блокируют)
                              </p>
                              <ul className="mt-1 list-disc space-y-0.5 pl-5">
                                {sendResult.warnings.map((warning) => (
                                  <li key={`${warning.field_key}-${warning.message}`}>
                                    {warning.field_label ? `${warning.field_label}: ` : ''}
                                    {warning.message}
                                  </li>
                                ))}
                              </ul>
                            </div>
                          )}
                          {sendResult.sabyError && (
                            <div
                              role="alert"
                              className="rounded border border-red-400 bg-red-50 px-3 py-2 text-xs text-red-900"
                            >
                              <p className="font-semibold">
                                {sendResult.sabyError.status || 'Ошибка Saby'}
                              </p>
                              {sendResult.sabyError.message && (
                                <p className="mt-0.5">{sendResult.sabyError.message}</p>
                              )}
                              {sendResult.sabyError.sabyMessage &&
                                sendResult.sabyError.sabyMessage !== sendResult.sabyError.message && (
                                  <p className="mt-0.5">
                                    Текст ошибки Saby: {sendResult.sabyError.sabyMessage}
                                  </p>
                                )}
                              {(sendErrorDocInfo || sendErrorFieldInfo) && (
                                <p className="mt-0.5 text-red-800">
                                  {sendErrorDocInfo && <span>Документ: {sendErrorDocInfo}</span>}
                                  {sendErrorDocInfo && sendErrorFieldInfo && <span> · </span>}
                                  {sendErrorFieldInfo && <span>Поле: {sendErrorFieldInfo}</span>}
                                </p>
                              )}
                            </div>
                          )}
                        </div>
                      )}
                    </td>
                  </tr>
                </Fragment>
              )
            })}
          </tbody>
        </table>
      </div>

      {/* Летающий ярлычок синхронизации слева (как «Вопросы перед отправкой»):
          свёрнут — значок с числом, раскрыт — единый блок со списком.
          Сами замечания дополнительно показаны у каждого документа. */}
      {(syncErrorsQuery.data?.length ?? 0) > 0 &&
        (() => {
          const allSyncIssues = syncErrorsQuery.data ?? []
          const syncErrors = allSyncIssues.filter(
            (issue) => issue.kind !== 'warning',
          )
          const syncWarnings = allSyncIssues.filter(
            (issue) => issue.kind === 'warning',
          )
          const hasErrors = syncErrors.length > 0
          const accentButton = hasErrors
            ? 'border-orange-600 bg-orange-500 hover:bg-orange-600'
            : 'border-amber-600 bg-amber-500 hover:bg-amber-600'
          // Строки-счётчики ярлычка: ошибки — стоп ⛔, предупреждения —
          // треугольник ⚠. Если есть и то и другое, видны оба сразу.
          // Ширина ярлычка — та же переменная --qa-tab-width, что у ярлычка
          // «Вопросы перед отправкой»: на узком экране оба одинаковы.
          const syncCountRows = (
            <>
              {syncErrors.length > 0 && (
                <span className="flex items-center gap-1.5 leading-none">
                  <span aria-hidden="true" className="text-lg leading-none">
                    ⛔
                  </span>
                  <span className="text-[22px] font-bold leading-none">
                    {syncErrors.length}
                  </span>
                </span>
              )}
              {syncWarnings.length > 0 && (
                <span className="flex items-center gap-1.5 leading-none">
                  <span
                    aria-hidden="true"
                    className="text-lg font-light leading-none"
                  >
                    ⚠
                  </span>
                  <span className="text-[22px] font-bold leading-none">
                    {syncWarnings.length}
                  </span>
                </span>
              )}
            </>
          )
          return (
            <div
              ref={syncRef}
              className="fixed left-0 z-40"
              style={{
                top: 'calc(var(--qa-stack-bottom, 12.5rem) + 0.5rem)',
              }}
            >
              {!syncOpen ? (
                <button
                  type="button"
                  onClick={() => setSyncOpen(true)}
                  aria-label={`Синхронизация с Saby: ошибок ${syncErrors.length}, предупреждений ${syncWarnings.length}. Нажмите, чтобы открыть список`}
                  title="Синхронизация с Saby — нажмите, чтобы открыть список"
                  style={{ width: 'var(--qa-tab-width, 80px)' }}
                  className={`flex min-h-14 flex-col items-center justify-center gap-1 overflow-hidden rounded-l-none rounded-r-xl border-2 border-l-0 px-2 py-1.5 text-white shadow-lg transition-[width] duration-200 ${accentButton}`}
                >
                  {syncCountRows}
                </button>
              ) : (
                <div
                  className={`flex max-w-[calc(100vw-1rem)] items-stretch overflow-hidden rounded-l-none rounded-r-2xl border-2 border-l-0 bg-white shadow-xl ${
                    hasErrors ? 'border-orange-500' : 'border-amber-500'
                  }`}
                >
                  <button
                    type="button"
                    onClick={() => setSyncOpen(false)}
                    aria-label="Свернуть список синхронизации"
                    title="Свернуть список синхронизации"
                    className={`flex w-16 shrink-0 flex-col items-center justify-center gap-1 text-white transition-colors ${accentButton}`}
                  >
                    {syncCountRows}
                  </button>
                  <div className="w-[min(19rem,calc(100vw-5.5rem))] min-w-0 p-3">
                    <div className="mb-1.5 flex items-center justify-between gap-3">
                      <span className="text-sm font-semibold text-slate-800">
                        Saby
                        {syncErrors.length > 0 && (
                          <span className="ml-2 text-xs font-bold text-red-700">
                            Ошибки: {syncErrors.length}
                          </span>
                        )}
                        {syncWarnings.length > 0 && (
                          <span className="ml-2 text-xs font-bold text-amber-700">
                            Вопросы: {syncWarnings.length}
                          </span>
                        )}
                      </span>
                      <button
                        type="button"
                        onClick={() => setSyncOpen(false)}
                        aria-label="Свернуть список синхронизации"
                        className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full border border-slate-300 text-sm leading-none text-slate-600 hover:bg-slate-100"
                      >
                        ×
                      </button>
                    </div>
                    <ul className="space-y-1">
                      {[...syncErrors, ...syncWarnings].map(renderSyncItem)}
                    </ul>
                  </div>
                </div>
              )}
            </div>
          )
        })()}

      <details open className="mt-4">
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
          {points.map((point) => {
            // У каждой точки выгрузки — своя ЭТрН и свой QR: связываем их
            // прямо в карточке пункта, а не ищем по всей таблице ниже.
            const linkedEtrn =
              point.kind === 'unload'
                ? documents.filter(
                    (doc) =>
                      doc.doc_type === 'ETRN' &&
                      (doc.route_point_id === point.id ||
                        (doc.route_point_id == null &&
                          !!point.address &&
                          doc.payload?.unload_point === point.address)),
                  )
                : []
            return (
            <div
              key={point.id}
              className="flex items-center justify-between gap-3 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2.5"
            >
              <div className="flex items-center gap-3">
                <span
                  aria-hidden="true"
                  className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-base font-bold text-white ${
                    point.kind === 'unload' ? 'bg-emerald-600' : 'bg-blue-600'
                  }`}
                >
                  {point.kind === 'unload' ? '↑' : '↓'}
                </span>
                <span>
                  <span className="block text-xs font-semibold uppercase tracking-wide text-slate-500">
                    {point.kind === 'unload' ? 'Выгрузка' : 'Загрузка'}
                  </span>
                  <span className="block font-medium text-slate-800">
                    {point.address || '—'}
                  </span>
                  {point.kind === 'unload' && (
                    <span className="mt-1 block">
                      {linkedEtrn.length > 0 ? (
                        <span className="flex flex-wrap items-center gap-1.5">
                          {linkedEtrn.map((doc) => {
                            const qr = qrByDocument[doc.id]
                            return (
                              <span
                                key={doc.id}
                                className="flex flex-wrap items-center gap-1.5"
                              >
                                <span className={statusBadge(documentStatusTone(doc))}>
                                  ЭТрН №{doc.number || '—'} ·{' '}
                                  {documentStatusLabel(doc)}
                                </span>
                                <UnsyncedBadge doc={doc} />
                                <button
                                  type="button"
                                  onClick={() => void handleQr(doc)}
                                  className="rounded-full border border-slate-300 bg-white px-2 py-0.5 text-xs font-medium text-slate-700 hover:bg-slate-100"
                                >
                                  QR-код этой ЭТрН
                                </button>
                                {qr &&
                                  (qr.url ? (
                                    <img
                                      src={qr.url}
                                      alt="QR-код ЭТрН этой точки выгрузки"
                                      className="h-24 w-24 rounded border border-slate-200 bg-white object-contain"
                                    />
                                  ) : (
                                    <span className="text-xs text-slate-500">
                                      {qr.message}
                                    </span>
                                  ))}
                              </span>
                            )
                          })}
                        </span>
                      ) : (
                        <span className="flex flex-wrap items-center gap-1.5">
                          <span className="rounded-full bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-800">
                            ЭТрН не создан
                          </span>
                          {!readOnly && (
                            <button
                              type="button"
                              disabled={generatingSource === 'point'}
                              onClick={() => generateMutation.mutate('point')}
                              className="rounded-full bg-blue-600 px-2 py-0.5 text-xs font-medium text-white hover:bg-blue-700 disabled:opacity-50"
                            >
                              Создать ЭТрН для этой выгрузки
                            </button>
                          )}
                        </span>
                      )}
                    </span>
                  )}
                </span>
              </div>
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
            )
          })}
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

      {syncFeedback && (
        <p
          role="status"
          className="mt-3 rounded border border-indigo-200 bg-indigo-50 px-2 py-1 text-xs text-indigo-800"
        >
          {syncFeedback}
        </p>
      )}
      {error && (
        <p className="mt-3 rounded bg-red-50 px-2 py-1 text-xs text-red-700">{error}</p>
      )}

      <details className="mt-4">
        <summary className="cursor-pointer text-sm font-semibold text-slate-800">
          История изменений и действий ({timelineQuery.data?.length ?? 0})
        </summary>
        {(timelineQuery.data?.length ?? 0) === 0 ? (
          <p className="mt-2 text-sm text-slate-500">
            Изменений пока нет — здесь будут все действия сотрудников и
            события транспортных документов по этому заказу.
          </p>
        ) : (
          <>
            <div
              className="mt-2 flex flex-wrap gap-1"
              role="radiogroup"
              aria-label="Фильтр истории"
            >
              {(
                [
                  { value: 'all', label: 'Все события' },
                  { value: 'user', label: 'Действия сотрудников' },
                  { value: 'docs', label: 'Транспортные документы' },
                ] as const
              ).map((option) => (
                <button
                  key={option.value}
                  type="button"
                  role="radio"
                  aria-checked={timelineFilter === option.value}
                  onClick={() => setTimelineFilter(option.value)}
                  className={`rounded-full px-3 py-1 text-xs font-medium transition-colors ${
                    timelineFilter === option.value
                      ? 'bg-blue-600 text-white'
                      : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
                  }`}
                >
                  {option.label}
                </button>
              ))}
            </div>
            <ol className="relative ml-2 mt-3 space-y-3 border-l-2 border-slate-200 pl-5">
              {(timelineQuery.data ?? [])
                .filter((event) => {
                  const isUser =
                    event.event_type === 'user_action' ||
                    event.event_type === 'error'
                  if (timelineFilter === 'user') return isUser
                  if (timelineFilter === 'docs') return !isUser
                  return true
                })
                .map((event) => {
                  const isUser = event.event_type === 'user_action'
                  const isError = event.event_type === 'error'
                  const author =
                    event.author_name ||
                    event.author_email ||
                    (event.author_user_id != null
                      ? `пользователь №${event.author_user_id}`
                      : '')
                  const badge = isError
                    ? { text: 'Ошибка', cls: 'bg-red-100 text-red-800' }
                    : event.event_type === 'saby_progress'
                      ? { text: 'Saby', cls: 'bg-sky-100 text-sky-800' }
                      : isUser
                      ? {
                          text: 'Сотрудник',
                          cls: 'bg-violet-100 text-violet-800',
                        }
                      : {
                          text: 'Документ',
                          cls: 'bg-blue-100 text-blue-800',
                        }
                  return (
                    <li key={event.id} className="relative">
                      <span
                        aria-hidden="true"
                        className={`absolute rounded-full border-2 border-white shadow ${
                          isUser
                            ? '-left-[26px] top-[5px] h-2 w-2'
                            : '-left-[27px] top-[6px] h-3 w-3'
                        } ${
                          isError
                            ? 'bg-red-500'
                            : isUser
                              ? 'bg-violet-500'
                              : event.event_type === 'saby_progress'
                                ? 'bg-sky-500'
                                : event.event_type === 'sent_to_saby'
                                ? 'bg-emerald-500'
                                : event.event_type === 'corrected'
                                  ? 'bg-amber-500'
                                  : 'bg-blue-500'
                        }`}
                      />
                      {/* Действия сотрудников — мелким шрифтом; события
                          документов остаются обычным размером. */}
                      <p
                        className={`flex flex-wrap items-center gap-2 ${
                          isUser
                            ? 'text-[13px] font-normal leading-[18px] text-slate-700'
                            : 'font-medium leading-6 text-slate-800'
                        }`}
                      >
                        <span>{event.title}</span>
                        <span
                          className={`rounded-full px-1.5 py-0.5 font-semibold leading-none ${badge.cls} ${
                            isUser ? 'text-[10px]' : 'text-[11px]'
                          }`}
                        >
                          {badge.text}
                        </span>
                      </p>
                      {event.description && (
                        <p
                          className={`break-words ${
                            isUser
                              ? 'text-xs text-slate-500'
                              : 'text-sm text-slate-500'
                          }`}
                        >
                          <TechnicalText text={event.description} />
                        </p>
                      )}
                      <p
                        className={
                          isUser
                            ? 'text-[11px] text-slate-400'
                            : 'text-xs text-slate-400'
                        }
                      >
                        {formatUploadedAt(event.occurred_at)}
                        {author ? ` · ${author}` : ''}
                      </p>
                    </li>
                  )
                })}
            </ol>
            {(timelineQuery.data ?? []).filter((event) => {
              const isUser =
                event.event_type === 'user_action' ||
                event.event_type === 'error'
              if (timelineFilter === 'user') return isUser
              if (timelineFilter === 'docs') return !isUser
              return true
            }).length === 0 && (
              <p className="mt-2 text-sm text-slate-500">
                В этой категории событий пока нет.
              </p>
            )}
          </>
        )}
      </details>

      {drawerDocument && (
        <>
          <div
            className="fixed inset-0 z-40 bg-slate-900/20"
            onClick={() => setDrawerDocId(null)}
            aria-hidden="true"
          />
          <aside
            className="fixed right-0 top-0 z-50 flex h-screen w-[min(44rem,100vw)] flex-col border-l-2 border-slate-300 bg-white shadow-2xl"
            aria-label="Просмотр документа"
          >
            <div className="flex items-start justify-between gap-3 border-b border-slate-200 px-5 py-4">
              <div className="min-w-0">
                <h2 className="text-base font-semibold text-slate-900">
                  {TRANSPORT_DOC_LABELS[drawerDocument.doc_type] ??
                    drawerDocument.doc_type}{' '}
                  <span className="font-normal text-slate-500">
                    № {drawerDocument.number || `doc-${drawerDocument.id}`}
                  </span>
                </h2>
                <div className="mt-1.5 flex flex-wrap items-center gap-2">
                  <span className={statusBadge(documentStatusTone(drawerDocument))}>
                    {documentStatusLabel(drawerDocument)}
                  </span>
                  <UnsyncedBadge doc={drawerDocument} />
                  {drawerDocument.saby_doc_id && (
                    <span className="text-xs text-slate-500">
                      Saby ID:{' '}
                      <button
                        type="button"
                        onClick={() =>
                          void copySabyId(
                            drawerDocument.id,
                            drawerDocument.saby_doc_id ?? '',
                          )
                        }
                        className="font-mono text-blue-700 underline decoration-dotted hover:text-blue-900"
                        title="Скопировать ID"
                      >
                        {drawerDocument.saby_doc_id}
                        {copiedDocId === drawerDocument.id ? ' ✓' : ''}
                      </button>
                    </span>
                  )}
                </div>
              </div>
              <button
                type="button"
                onClick={() => setDrawerDocId(null)}
                aria-label="Закрыть просмотр"
                className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-slate-300 text-lg leading-none text-slate-600 hover:bg-slate-100"
              >
                ×
              </button>
            </div>

            <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-4">
              {drawerDocument?.doc_type === 'ETRN' && (
                <section className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                  <h3 className="mb-2 text-sm font-semibold text-slate-800">
                    QR из Saby
                  </h3>
                  {drawerQr?.url ? (
                    <div className="flex items-start gap-3">
                      <img
                        src={drawerQr.url}
                        alt="QR-код из Saby"
                        className="h-28 w-28 shrink-0 rounded border border-slate-200 bg-white p-1"
                      />
                      <p className="text-xs text-slate-600">
                        QR сформирован Saby (ГИС ЭПД) после регистрации титулов
                        ЭТрН. Локально код не создаётся.
                      </p>
                    </div>
                  ) : (
                    <p className="text-xs text-slate-600">
                      {drawerQr?.message ||
                        'Saby ещё не прислал QR-код — он появится после регистрации титулов ЭТрН.'}
                    </p>
                  )}
                </section>
              )}

              <section>
                <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold text-slate-800">
                    Подготовленный документ (JSON)
                  </h3>
                  <span className="flex flex-wrap gap-2 text-[11px]">
                    <span className="rounded bg-amber-100 px-2 py-0.5 text-amber-800">
                      ⚠ не заполнено / предупреждение
                    </span>
                    <span className="rounded bg-red-100 px-2 py-0.5 text-red-800">
                      ⛔ ошибка
                    </span>
                  </span>
                </div>
                <JsonTree
                  value={drawerDocument.payload ?? {}}
                  marks={drawerMarks}
                  rootLabel={
                    TRANSPORT_DOC_LABELS[drawerDocument.doc_type] ??
                    drawerDocument.doc_type
                  }
                />
              </section>
            </div>

            <div className="flex flex-wrap items-center gap-2 border-t border-slate-200 px-5 py-3">
              {!readOnly && drawerDocument.saby_doc_id && (
                <button
                  type="button"
                  disabled={refreshingId === drawerDocument.id}
                  onClick={() => refreshMutation.mutate(drawerDocument.id)}
                  className="min-h-9 rounded-lg border-2 border-indigo-400 bg-indigo-50 px-3 py-1.5 text-xs font-semibold text-indigo-800 hover:bg-indigo-100 disabled:opacity-50"
                >
                  Обновить из Saby
                </button>
              )}
              {!readOnly &&
                drawerDocument.saby_doc_id &&
                isDraftDocument(drawerDocument) && (
                  <button
                    type="button"
                    disabled={savingDraftId === drawerDocument.id}
                    onClick={() => saveDraftMutation.mutate(drawerDocument.id)}
                    className="min-h-9 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
                  >
                    {savingDraftId === drawerDocument.id
                      ? '⏳ Сохраняем'
                      : 'Сохранить в Saby'}
                  </button>
                )}
              {!readOnly &&
                drawerDocument.status !== 'sent_to_saby' &&
                !(
                  drawerDocument.doc_type === 'EZZ' &&
                  Boolean(drawerDocument.saby_doc_id) &&
                  Boolean((drawerDocument.payload as { saby?: unknown } | undefined)?.saby)
                ) && (
                <button
                  type="button"
                  disabled={sendingId === drawerDocument.id}
                  onClick={() => sendMutation.mutate(drawerDocument.id)}
                  className="min-h-9 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
                >
                  Отправить в Saby
                </button>
              )}
              <button
                type="button"
                onClick={() => setDrawerDocId(null)}
                className="min-h-9 rounded-lg border-2 border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-100"
              >
                Закрыть
              </button>
            </div>
          </aside>
        </>
      )}
    </section>
  )
}
