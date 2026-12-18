import { useState } from 'react'
import { useDropzone } from 'react-dropzone'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { getErrorMessage } from '../api/client'
import { getCurrentUser } from '../api/auth'
import { listAssignableUsers } from '../api/users'
import { listStatuses } from '../api/statuses'
import DealFieldsPanel from '../components/DealFieldsPanel'
import DocumentViewer from '../components/DocumentViewer'
import FleetPicker, { fleetVehicleKey } from '../components/FleetPicker'
import AnimatedDots from '../components/AnimatedDots'
import FilesDrawer, { FilesDrawerTab } from '../components/FilesDrawer'
import UserCombobox from '../components/UserCombobox'
import TransportDocumentsPanel from '../components/TransportDocumentsPanel'
import {
  getTransportDocuments,
  syncExpeditorDocuments,
  TRANSPORT_DOC_LABELS,
  TRANSPORT_STATUS_LABELS,
  type TransportDocumentItem,
} from '../api/transport'
import {
  FALLBACK_DOCUMENT_TYPES,
  getDealStatusLabel,
  SECTION_TABS,
  type DocumentItem,
} from '../api/types'
import {
  addFieldRow,
  deleteDeal,
  deleteDocument,
  deleteFieldRow,
  downloadChecklistCsv,
  getChecklist,
  getDeal,
  getDealFields,
  getDocumentTypes,
  getDocuments,
  getFleetVehicles,
  pickFleetVehicle,
  updateDeal,
  updateDealField,
  updateDocumentTab,
  updateDocumentType,
  uploadDocuments,
  type FleetVehicle,
} from '../api/deals'
import { fromDateInputValue, toDateInputValue } from '../api/dates'

// Иконка вида перевозки для кнопок выбора сценария.
function CarrierIcon({ kind }: { kind: 'own' | 'hired' | 'mixed' }) {
  const common = {
    fill: 'none',
    stroke: 'currentColor',
    strokeWidth: 1.8,
    strokeLinecap: 'round' as const,
    strokeLinejoin: 'round' as const,
    viewBox: '0 0 24 24',
    className: 'h-5 w-5 shrink-0',
    'aria-hidden': true,
  }
  if (kind === 'own') {
    return (
      <svg {...common}>
        <path d="M2 5h11v10H2z" />
        <path d="M13 9h4.2L21 13v2h-8z" />
        <circle cx="6.5" cy="17.5" r="1.7" />
        <circle cx="16.8" cy="17.5" r="1.7" />
      </svg>
    )
  }
  if (kind === 'hired') {
    return (
      <svg {...common}>
        <path d="M2 7h10v8H2z" />
        <path d="M12 10h3.5L18 12.5V15h-6z" />
        <circle cx="6" cy="17.5" r="1.6" />
        <circle cx="15" cy="17.5" r="1.6" />
        <path d="M15.5 3H21v5.5" />
        <path d="M21 3l-6.5 6.5" />
      </svg>
    )
  }
  return (
    <svg {...common}>
      <path d="M4 7h12" />
      <path d="M13.5 4L16.5 7l-3 3" />
      <path d="M20 17H8" />
      <path d="M10.5 14L7.5 17l3 3" />
    </svg>
  )
}

// Крупная кнопка-переключатель настройки сценария перевозки:
// удобно нажимать, состояние видно по цвету и положению ползунка.
function ScenarioToggle({
  pressed,
  disabled,
  onToggle,
  label,
}: {
  pressed: boolean
  disabled: boolean
  onToggle: () => void
  label: string
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={pressed}
      disabled={disabled}
      onClick={onToggle}
      className={`flex min-h-12 items-center gap-3 rounded-xl border-2 px-4 py-2.5 text-left text-sm font-medium shadow-sm transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
        pressed
          ? 'border-blue-600 bg-blue-50 text-slate-800 hover:bg-blue-100'
          : 'border-slate-300 bg-white text-slate-700 hover:border-blue-400 hover:text-blue-800'
      }`}
    >
      <span
        aria-hidden="true"
        className={`flex h-7 w-12 shrink-0 items-center rounded-full p-1 transition-colors ${
          pressed ? 'bg-blue-600' : 'bg-slate-300'
        }`}
      >
        <span
          className={`h-5 w-5 rounded-full bg-white shadow transition-transform ${
            pressed ? 'translate-x-5' : 'translate-x-0'
          }`}
        />
      </span>
      <span>{label}</span>
      <span
        className={`ml-1 text-xs font-semibold ${
          pressed ? 'text-blue-600' : 'text-slate-400'
        }`}
      >
        {pressed ? 'Вкл' : 'Выкл'}
      </span>
    </button>
  )
}

export default function DealDetail() {
  const { dealId } = useParams()
  const id = Number(dealId)
  const enabled = Number.isFinite(id) && id > 0
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [statusError, setStatusError] = useState('')
  // Распознанный текст, открытый в окне просмотра, и ошибка просмотра файла.
  const [ocrText, setOcrText] = useState<{ documentId: number; text: string } | null>(
    null,
  )
  const [viewerError, setViewerError] = useState('')
  const [viewerDocument, setViewerDocument] = useState<DocumentItem | null>(null)
  const [syncMessage, setSyncMessage] = useState('')
  const [syncKind, setSyncKind] = useState<
    'ok' | 'info' | 'empty' | 'error' | null
  >(null)
  const [fleetMessage, setFleetMessage] = useState('')
  const [fleetError, setFleetError] = useState('')
  // Предупреждения о несоответствии выбранной машины требованию заявки.
  const [fleetWarning, setFleetWarning] = useState('')
  const [filesDrawerOpen, setFilesDrawerOpen] = useState(false)
  // null — все файлы заказа (общая зона), ключ раздела — только его файлы.
  const [filesDrawerTab, setFilesDrawerTab] = useState<string | null>(null)

  // Ручка «Файлы» переключает панель: повторный клик по той же ручке
  // сворачивает её; клик по другой ручке — переключает фильтр раздела.
  function toggleFilesDrawer(tabKey: string | null): void {
    if (filesDrawerOpen && filesDrawerTab === tabKey) {
      setFilesDrawerOpen(false)
      return
    }
    setFilesDrawerTab(tabKey)
    setFilesDrawerOpen(true)
  }

  const dealQuery = useQuery({
    queryKey: ['deal', id],
    queryFn: () => getDeal(id),
    enabled,
  })
  const documentsQuery = useQuery({
    queryKey: ['documents', id],
    queryFn: () => getDocuments(id),
    enabled,
  })
  // Транспортные документы: нужны для блока ПЭ/ЭР и предупреждения
  // при снятии галочки экспедитора (тот же ключ кэша, что у панели ниже).
  const transportDocsQuery = useQuery({
    queryKey: ['transport-documents', id],
    queryFn: () => getTransportDocuments(id),
    enabled,
  })
  const checklistQuery = useQuery({
    queryKey: ['checklist', id],
    queryFn: () => getChecklist(id),
    enabled,
  })
  // Свой транспорт: список машин компании нужен сразу при выборе сценария
  // «Свой транспорт»/«Смешанный», а не после ручного заполнения вкладки.
  const isOwnCarrier =
    dealQuery.data?.carrier_type === 'own' ||
    dealQuery.data?.carrier_type === 'mixed'
  const fleetQuery = useQuery({
    queryKey: ['fleet-vehicles', id],
    queryFn: () => getFleetVehicles(id),
    enabled: enabled && isOwnCarrier,
  })
  const fleetPickMutation = useMutation({
    mutationFn: (vehicle: FleetVehicle) => pickFleetVehicle(id, vehicle.values),
    onSuccess: (data, vehicle) => {
      queryClient.setQueryData(['fleet-vehicles', id], data.vehicles)
      queryClient.invalidateQueries({ queryKey: ['deal-fields', id] })
      queryClient.invalidateQueries({ queryKey: ['checklist', id] })
      queryClient.invalidateQueries({ queryKey: ['deal', id] })
      queryClient.invalidateQueries({ queryKey: ['timeline-events', id] })
      setFleetError('')
      setFleetWarning(data.warnings.join(' '))
      setFleetMessage(
        `Машина «${vehicle.label || vehicle.plate || vehicle.vin}» добавлена в раздел «Назначенный транспорт».`,
      )
      navigate(`/deals/${id}?tab=vehicles`)
    },
    onError: (error: unknown) => {
      setFleetMessage('')
      setFleetWarning('')
      setFleetError(getErrorMessage(error))
    },
  })
  // Крестик на уже добавленной машине: убрать её строку из раздела «Транспорт».
  const fleetRemoveMutation = useMutation({
    mutationFn: (vehicle: FleetVehicle) =>
      deleteFieldRow(id, 'vehicles', vehicle.row_id),
    onSuccess: (_data, vehicle) => {
      queryClient.invalidateQueries({ queryKey: ['deal-fields', id] })
      queryClient.invalidateQueries({ queryKey: ['fleet-vehicles', id] })
      queryClient.invalidateQueries({ queryKey: ['checklist', id] })
      queryClient.invalidateQueries({ queryKey: ['deal', id] })
      queryClient.invalidateQueries({ queryKey: ['timeline-events', id] })
      setFleetError('')
      setFleetWarning('')
      setFleetMessage(
        `Машина «${vehicle.label || vehicle.plate || vehicle.vin}» убрана из раздела «Назначенный транспорт».`,
      )
    },
    onError: (error: unknown) => {
      setFleetMessage('')
      setFleetWarning('')
      setFleetError(getErrorMessage(error))
    },
  })
  const userQuery = useQuery({
    queryKey: ['current-user'],
    queryFn: getCurrentUser,
    staleTime: 5 * 60 * 1000,
  })
  const statusesQuery = useQuery({
    queryKey: ['statuses'],
    queryFn: () => listStatuses(),
  })
  const assignableQuery = useQuery({
    queryKey: ['assignable-users'],
    queryFn: listAssignableUsers,
    enabled: dealQuery.data?.can_assign ?? false,
  })
  const documentTypesQuery = useQuery({
    queryKey: ['document-types'],
    queryFn: getDocumentTypes,
  })
  const documentTypes = documentTypesQuery.data?.length
    ? documentTypesQuery.data
    : FALLBACK_DOCUMENT_TYPES

  function refreshDealData(): void {
    queryClient.invalidateQueries({ queryKey: ['documents', id] })
    queryClient.invalidateQueries({ queryKey: ['checklist', id] })
    queryClient.invalidateQueries({ queryKey: ['deal', id] })
    queryClient.invalidateQueries({ queryKey: ['deals'] })
  }

  // Общая зона загрузки карточки: файлы сами распределяются по разделам.
  const [dropMessage, setDropMessage] = useState('')
  const [dropError, setDropError] = useState('')
  const pageDropMutation = useMutation({
    mutationFn: (files: File[]) => uploadDocuments(id, files),
    onSuccess: (docs) => {
      refreshDealData()
      queryClient.invalidateQueries({ queryKey: ['deal-fields', id] })
      const parts = docs.map(
        (doc) =>
          `${doc.filename} → ${
            SECTION_TABS.find((tab) => tab.key === doc.tab_key)?.label ??
            'Другое'
          }`,
      )
      setDropMessage(`Распределено по разделам: ${parts.join('; ')}`)
      setDropError('')
    },
    onError: (error: unknown) => {
      setDropMessage('')
      setDropError(getErrorMessage(error))
    },
  })
  const { getRootProps, getInputProps, isDragActive } = useDropzone({
    accept: {
      'image/jpeg': ['.jpg', '.jpeg', '.bmp', '.tif', '.tiff', '.webp'],
      'image/png': ['.png'],
      'application/pdf': ['.pdf'],
      'application/msword': ['.doc'],
      'application/vnd.openxmlformats-officedocument.wordprocessingml.document': [
        '.docx',
      ],
    },
    disabled: !(dealQuery.data?.can_edit ?? false),
    onDrop: (files: File[]) => {
      if (files.length > 0) pageDropMutation.mutate(files)
    },
  })

  const deleteDocMutation = useMutation({
    mutationFn: deleteDocument,
    onSuccess: refreshDealData,
  })

  // Ручная смена типа: сервер запоминает источник и больше не перезаписывает его.
  const typeMutation = useMutation({
    mutationFn: ({
      documentId,
      docType,
    }: {
      documentId: number
      docType: string
    }) => updateDocumentType(documentId, docType),
    onSuccess: refreshDealData,
  })

  // Перенос документа в раздел применяется сразу при выборе, без кнопки.
  const tabMutation = useMutation({
    mutationFn: ({
      documentId,
      tab,
    }: {
      documentId: number
      tab: string
    }) => updateDocumentTab(documentId, tab),
    onSuccess: () => {
      refreshDealData()
      // Перенос заполняет поля раздела — обновляем и панель полей.
      queryClient.invalidateQueries({ queryKey: ['deal-fields', id] })
    },
  })

  // Удаление документа только после явного подтверждения пользователем.
  function handleDeleteDocument(document: DocumentItem): void {
    const confirmed = window.confirm(
      `Удалить документ «${document.filename}»? Действие необратимо.`,
    )
    if (confirmed) deleteDocMutation.mutate(document.id)
  }

  // Выгрузка чек-листа по полям сделки в CSV.
  async function exportChecklist(): Promise<void> {
    setViewerError('')
    try {
      await downloadChecklistCsv(id)
    } catch (error) {
      setViewerError(getErrorMessage(error))
    }
  }

  // Пустой OCR не требует запроса к API — показываем сообщение в строке.
  function showOcrText(document: DocumentItem): void {
    if (!document.ocr_text) return
    setViewerError('')
    setOcrText({ documentId: document.id, text: document.ocr_text })
  }

  const statusMutation = useMutation({
    mutationFn: (statusId: number) => updateDeal(id, { status_id: statusId }),
    onSuccess: () => {
      setStatusError('')
      queryClient.invalidateQueries({ queryKey: ['deal', id] })
      queryClient.invalidateQueries({ queryKey: ['deals'] })
    },
    onError: (error: unknown) => setStatusError(getErrorMessage(error)),
  })

  const assignMutation = useMutation({
    mutationFn: (userId: number | null) =>
      updateDeal(id, { assigned_to_id: userId }),
    onSuccess: () => {
      setStatusError('')
      queryClient.invalidateQueries({ queryKey: ['deal', id] })
      queryClient.invalidateQueries({ queryKey: ['deals'] })
    },
    onError: (error: unknown) => setStatusError(getErrorMessage(error)),
  })

  // Сценарий нужен только системе: он определяет набор запрашиваемых документов.
  const scenarioMutation = useMutation({
    mutationFn: (input: {
      carrier_type?: 'own' | 'hired' | 'mixed'
      has_expeditor?: boolean
      expeditor_side?: '' | 'external' | 'us'
      takes_ownership?: boolean
      created_at?: string
    }) => updateDeal(id, input),
    onSuccess: () => {
      setStatusError('')
      queryClient.invalidateQueries({ queryKey: ['deal', id] })
      queryClient.invalidateQueries({ queryKey: ['scenario', id] })
    },
    onError: (error: unknown) => setStatusError(getErrorMessage(error)),
  })

  // Даты загрузки/выгрузки живут в разделе «Маршрут» полей заказа, но
  // выбираются прямо в шапке карточки — как и дата заказа.
  const fieldsQuery = useQuery({
    queryKey: ['deal-fields', id],
    queryFn: () => getDealFields(id),
    enabled: Number.isFinite(id),
  })
  const routeRow = fieldsQuery.data?.tabs
    .find((tab) => tab.key === 'route')
    ?.rows[0]
  const routeFieldValue = (key: string): string =>
    routeRow?.values.find((field) => field.key === key)?.value ?? ''

  const routeDateMutation = useMutation({
    mutationFn: async (input: {
      fieldKey: 'дата_погрузки' | 'дата_выгрузки'
      value: string | null
    }) => {
      let rowId = routeRow?.id
      if (!rowId) {
        const created = await addFieldRow(id, 'route')
        rowId = created.tabs.find((tab) => tab.key === 'route')?.rows[0]?.id
        if (!rowId) throw new Error('Не удалось создать раздел «Маршрут»')
        queryClient.setQueryData(['deal-fields', id], created)
      }
      return updateDealField(id, {
        tab: 'route',
        row_id: rowId,
        field_key: input.fieldKey,
        value: input.value,
      })
    },
    onSuccess: (data) => {
      setStatusError('')
      queryClient.setQueryData(['deal-fields', id], data)
      queryClient.invalidateQueries({ queryKey: ['deal', id] })
    },
    onError: (error: unknown) => setStatusError(getErrorMessage(error)),
  })

  // Синхронизация ПЭ/ЭР из Saby по контрагентам сделки.
  const syncExpeditorMutation = useMutation({
    mutationFn: () => syncExpeditorDocuments(id),
    onSuccess: (data) => {
      setSyncKind(data.created > 0 ? 'ok' : data.found > 0 ? 'info' : 'empty')
      setSyncMessage(
        data.created > 0
          ? `Из Saby синхронизировано документов: ${data.created}`
          : data.found > 0
            ? 'В Saby найдены документы, но новых среди них нет (уже в заказе)'
            : 'В Saby экспедиторских документов по контрагентам этого заказа не найдено',
      )
      queryClient.invalidateQueries({ queryKey: ['transport-documents', id] })
      queryClient.invalidateQueries({ queryKey: ['timeline-events', id] })
    },
    onError: (error: unknown) => {
      setSyncKind('error')
      setSyncMessage(getErrorMessage(error))
    },
  })

  // Переключатель «Есть экспедитор»: снятие при заполненных ПЭ/ЭР предупреждает,
  // что документы уберутся из набора перевозки.
  async function handleHasExpeditorToggle(nextChecked: boolean): Promise<void> {
    if (nextChecked) {
      scenarioMutation.mutate({ has_expeditor: true })
      return
    }
    // При смешанной перевозке ПЭ и ЭР нужны и без этой галочки.
    if (dealQuery.data?.carrier_type === 'mixed') {
      scenarioMutation.mutate({ has_expeditor: false })
      return
    }

    let docs = transportDocsQuery.data
    if (!docs) {
      try {
        docs = (await transportDocsQuery.refetch()).data ?? []
      } catch {
        docs = []
      }
    }
    const filled = (docs ?? []).filter(
      (doc) => doc.doc_type === 'PE' || doc.doc_type === 'ER',
    )
    if (filled.length > 0) {
      const names = [
        ...new Set(
          filled.map((doc) => TRANSPORT_DOC_LABELS[doc.doc_type] ?? doc.doc_type),
        ),
      ]
      const confirmed = window.confirm(
        `Вы уверены, что хотите убрать галочку «Есть экспедитор»? ` +
          `Заполненные документы (${names.join(', ')}) будут убраны ` +
          `из набора документов перевозки.`,
      )
      if (!confirmed) {
        // Кнопка управляемая: состояние не меняем, она остаётся включённой.
        return
      }
    }
    scenarioMutation.mutate({ has_expeditor: false })
  }

  // Удаление заказа доступно из карточки: у списка больше нет кнопки «Удалить».
  const deleteDealMutation = useMutation({
    mutationFn: () => deleteDeal(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['deals'] })
      navigate('/deals')
    },
    onError: (error: unknown) => setStatusError(getErrorMessage(error)),
  })

  function handleDeleteDeal(): void {
    if (
      !window.confirm(
        'Поместить заказ в корзину? Данные и файлы сохранятся — заказ можно будет восстановить из корзины в списке заказов.',
      )
    ) {
      return
    }
    deleteDealMutation.mutate()
  }

  // Поделиться заказом и копирование ссылки на страницу.
  const [linkCopied, setLinkCopied] = useState(false)
  const [linkError, setLinkError] = useState('')

  async function copyPageLink(): Promise<void> {
    setLinkError('')
    try {
      await navigator.clipboard.writeText(window.location.href)
      setLinkCopied(true)
      window.setTimeout(() => setLinkCopied(false), 2000)
    } catch {
      // Запасной путь для браузеров/контекстов без Clipboard API.
      let legacyCopied = false
      try {
        const textarea = document.createElement('textarea')
        textarea.value = window.location.href
        textarea.style.position = 'fixed'
        textarea.style.opacity = '0'
        document.body.appendChild(textarea)
        textarea.focus()
        textarea.select()
        legacyCopied = document.execCommand('copy')
        textarea.remove()
      } catch {
        legacyCopied = false
      }
      if (legacyCopied) {
        setLinkCopied(true)
        window.setTimeout(() => setLinkCopied(false), 2000)
      } else {
        setLinkError(
          'Не удалось скопировать ссылку — скопируйте адрес из адресной строки.',
        )
      }
    }
  }

  async function handleShare(): Promise<void> {
    const title = dealQuery.data?.title
      ? `Заказ: ${dealQuery.data.title}`
      : 'Заказ'
    if (navigator.share) {
      try {
        await navigator.share({ title, url: window.location.href })
        return
      } catch (err) {
        if ((err as Error)?.name === 'AbortError') return
      }
    }
    await copyPageLink()
  }

  // Завершить заказ можно, только когда заполнены все разделы И каждый
  // требуемый документ принят в Saby (как гейт на бэкенде; по точкам
  // выгрузки ЭТрН точнее проверяет сервер при попытке смены статуса).
  const missingSections = checklistQuery.data?.missing ?? []
  const acceptedInSaby = (doc: TransportDocumentItem): boolean =>
    doc.status === 'sent_to_saby' ||
    (doc.status === 'corrected' &&
      (doc.payload as Record<string, unknown>)?.sent_to_saby === true)
  const docsAccepted =
    (dealQuery.data?.required_transport_types ?? []).every((type) =>
      (transportDocsQuery.data ?? []).some(
        (doc) => doc.doc_type === type && acceptedInSaby(doc),
      ),
    ) &&
    (transportDocsQuery.data ?? []).length > 0
  const canComplete =
    checklistQuery.data != null &&
    missingSections.length === 0 &&
    docsAccepted

  if (!enabled) {
    return <p className="text-red-600">Неверный номер заказа.</p>
  }

  if (dealQuery.isLoading) {
    return <p className="text-slate-600">Загрузка заказа…</p>
  }

  if (dealQuery.isError) {
    return <p className="text-red-600">{getErrorMessage(dealQuery.error)}</p>
  }

  // Права приходят с сервера: владелец, назначенный, admin или матрица.
  const deal = dealQuery.data
  const canEdit = deal?.can_edit ?? false
  const canAssign = deal?.can_assign ?? false
  const isOwner = deal?.is_owner ?? false
  const isAdmin = userQuery.data?.role === 'admin'
  const canDelete = isOwner || isAdmin
  const statuses = statusesQuery.data ?? []
  const assignableUsers = assignableQuery.data ?? []
  const statusColor = deal?.status_color || '#64748b'
  // Блок экспедиторских документов показываем, когда ПЭ/ЭР нужны по сценарию.
  const showExpeditorBlock = Boolean(
    deal?.has_expeditor || deal?.carrier_type === 'mixed',
  )
  // Фокус карточки по текущему статусу: что нужно сотруднику прямо сейчас.
  const statusFocus = (
    {
      open: {
        title: 'Новый заказ',
        text: 'Подберите контрагентов и водителя — от этого зависят документы.',
        action: 'tab',
        tab: 'counterparties',
        button: 'Подобрать контрагента',
      },
      expeditor_docs: {
        title: 'Поручение и расписка экспедитора',
        text: 'Соберите ПЭ и ЭР по настройкам перевозки ниже и синхронизируйте из Saby.',
        action: 'settings',
        button: 'Экспедиторские документы',
      },
      carrier_invited: {
        title: 'Перевозчик приглашён',
        text: 'Проверьте водителя и транспорт и дождитесь подтверждения.',
        action: 'tab',
        tab: 'drivers',
        button: 'Водитель и ТС',
      },
      carrier_confirmed: {
        title: 'Перевозчик подтвердил',
        text: 'Заполните маршрут и груз к отправке.',
        action: 'tab',
        tab: 'route',
        button: 'Маршрут',
      },
      approved: {
        title: 'Утверждено',
        text: 'Проверьте груз и стоимость перед отправкой.',
        action: 'tab',
        tab: 'cargo',
        button: 'Груз',
      },
      cargo_sent: {
        title: 'Груз отправлен',
        text: 'Отслеживайте ЭТрН и события по доставке.',
        action: 'transport',
        button: 'Транспортные документы',
      },
      unloading: {
        title: 'Выгрузка и принятие груза',
        text: 'Проверьте приёмку груза и документы в пути.',
        action: 'transport',
        button: 'Транспортные документы',
      },
      etrn_sent: {
        title: 'ЭТрН отправлен в Saby',
        text: 'Дождитесь подтверждения и завершения цепочки в Saby.',
        action: 'transport',
        button: 'Транспортные документы',
      },
    } as Record<
      string,
      {
        title: string
        text: string
        action: 'tab' | 'settings' | 'transport'
        tab?: string
        button: string
      }
    >
  )[deal?.status_code ?? ''] ?? null

  function handleStatusFocus(): void {
    if (!statusFocus) return
    if (statusFocus.action === 'tab' && statusFocus.tab) {
      navigate(`/deals/${id}?tab=${encodeURIComponent(statusFocus.tab)}`)
    } else if (statusFocus.action === 'settings') {
      const el = document.getElementById(
        'deal-carrier-settings',
      ) as HTMLDetailsElement | null
      if (el) {
        el.open = true
        el.scrollIntoView({ block: 'center' })
      }
    } else {
      document
        .getElementById('transport-documents-panel')
        ?.scrollIntoView({ block: 'start' })
    }
  }
  const statusName = deal?.status_name || getDealStatusLabel(deal?.status ?? 'open')
  // Соседние статусы для кнопок «назад/вперёд» у выпадашки статуса:
  // порядок — sort_order справочника, затем id.
  const orderedStatuses = [...statuses].sort(
    (a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0) || a.id - b.id,
  )
  const statusIndex = orderedStatuses.findIndex(
    (status) => status.id === deal?.status_id,
  )
  const prevStatus =
    statusIndex > 0 ? orderedStatuses[statusIndex - 1] : undefined
  const nextStatus =
    statusIndex >= 0 && statusIndex < orderedStatuses.length - 1
      ? orderedStatuses[statusIndex + 1]
      : undefined

  return (
    <section className="space-y-6">
      <div>
        <Link to="/deals" className="text-sm text-blue-600 hover:underline">
          ← К списку заказов
        </Link>
        <div className="mt-2 flex items-center justify-between gap-4">
          <h1 className="text-2xl font-semibold">
            {deal?.number ? `№ ${deal.number} · ` : ''}
            {deal?.title}
          </h1>
          <span
            className="deal-status-pill inline-flex items-center gap-1.5 rounded-full border px-2 py-1 text-xs font-medium"
            style={{
              borderColor: statusColor,
              backgroundColor: `${statusColor}1a`,
              color: statusColor,
            }}
          >
            <span
              className="h-2 w-2 rounded-full"
              style={{ backgroundColor: statusColor }}
              aria-hidden="true"
            />
            {statusName}
          </span>
        </div>

        <div className="mt-3 flex flex-wrap items-end gap-4">
          <div className="flex flex-col gap-1 text-xs text-slate-600">
            <span>Статус</span>
            <div className="flex items-center gap-1">
              <button
                type="button"
                aria-label={
                  prevStatus
                    ? `Вернуть в статус «${prevStatus.name}»`
                    : 'Предыдущего статуса нет'
                }
                title={
                  prevStatus
                    ? `Назад: ${prevStatus.name}`
                    : 'Предыдущего статуса нет'
                }
                disabled={
                  !canEdit ||
                  statusMutation.isPending ||
                  !prevStatus
                }
                onClick={() => prevStatus && statusMutation.mutate(prevStatus.id)}
                className="flex h-8 w-8 shrink-0 items-center justify-center rounded border border-slate-300 bg-white text-base text-slate-700 hover:bg-blue-50 hover:text-blue-800 disabled:cursor-not-allowed disabled:opacity-40"
              >
                ‹
              </button>
              <select
                aria-label="Статус заказа"
                value={deal?.status_id ?? ''}
                disabled={!canEdit || statusMutation.isPending || statuses.length === 0}
                onChange={(event) =>
                  statusMutation.mutate(Number(event.target.value))
                }
                className="rounded border border-slate-300 bg-white px-2 py-1 text-sm text-slate-900 disabled:cursor-not-allowed disabled:bg-slate-50"
              >
                {deal?.status_id == null && <option value="">—</option>}
                {statuses.map((status) => (
                  <option
                    key={status.id}
                    value={status.id}
                    disabled={status.code === 'complete' && !canComplete}
                  >
                    {status.name}
                  </option>
                ))}
              </select>
              <button
                type="button"
                aria-label={
                  nextStatus
                    ? `Перевести в статус «${nextStatus.name}»`
                    : 'Следующего статуса нет'
                }
                title={
                  nextStatus
                    ? `Вперёд: ${nextStatus.name}`
                    : 'Следующего статуса нет'
                }
                disabled={
                  !canEdit ||
                  statusMutation.isPending ||
                  !nextStatus ||
                  (nextStatus.code === 'complete' && !canComplete)
                }
                onClick={() => nextStatus && statusMutation.mutate(nextStatus.id)}
                className="flex h-8 w-8 shrink-0 items-center justify-center rounded border border-slate-300 bg-white text-base text-slate-700 hover:bg-blue-50 hover:text-blue-800 disabled:cursor-not-allowed disabled:opacity-40"
              >
                ›
              </button>
            </div>
          </div>

          {canAssign ? (
            <label className="flex flex-col gap-1 text-xs text-slate-600">
              Назначена
              <UserCombobox
                className="w-64 max-w-full"
                users={assignableUsers}
                value={deal?.assigned_to_id ?? null}
                disabled={assignMutation.isPending}
                onChange={(userId) => assignMutation.mutate(userId)}
              />
            </label>
          ) : (
            <p className="text-xs text-slate-600">
              Назначена:{' '}
              <span className="font-medium text-slate-800">
                {deal?.assigned_to_email || 'не назначена'}
              </span>
            </p>
          )}
          <label className="flex flex-col gap-1 text-xs text-slate-600">
            Дата заказа
            <input
              type="date"
              value={(deal?.created_at ?? '').slice(0, 10)}
              disabled={!canEdit || scenarioMutation.isPending}
              onChange={(event) => {
                if (event.target.value) {
                  scenarioMutation.mutate({
                    created_at: `${event.target.value}T12:00:00`,
                  })
                }
              }}
              className="rounded border border-slate-300 bg-white px-2 py-1 text-sm text-slate-900 disabled:cursor-not-allowed disabled:bg-slate-50 disabled:text-slate-500"
            />
          </label>
          {(
            [
              { key: 'дата_погрузки', label: 'Дата загрузки' },
              { key: 'дата_выгрузки', label: 'Дата выгрузки' },
            ] as const
          ).map((dateField) => (
            <label
              key={dateField.key}
              className="flex flex-col gap-1 text-xs text-slate-600"
            >
              {dateField.label}
              <input
                type="date"
                value={toDateInputValue(routeFieldValue(dateField.key))}
                disabled={!canEdit || routeDateMutation.isPending}
                onChange={(event) =>
                  routeDateMutation.mutate({
                    fieldKey: dateField.key,
                    value: fromDateInputValue(event.target.value) || null,
                  })
                }
                className="rounded border border-slate-300 bg-white px-2 py-1 text-sm text-slate-900 disabled:cursor-not-allowed disabled:bg-slate-50 disabled:text-slate-500"
              />
            </label>
          ))}
          {routeDateMutation.isPending && (
            <span className="self-end pb-1 text-xs text-slate-500">Сохраняем…</span>
          )}

        </div>

        <details
          id="deal-carrier-settings"
          className="mt-4 w-full scroll-mt-4 overflow-hidden rounded-lg border-2 border-blue-300 bg-blue-50 shadow-sm"
        >
          <summary className="w-full cursor-pointer rounded-t-lg bg-blue-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-blue-700">
            Настройки перевозки
          </summary>
          <div className="px-4 pb-4 pt-3">
          <div className="space-y-3">
            <div className="flex flex-col gap-1 text-xs text-slate-600">
              <span>Перевозка</span>
              <div
                role="radiogroup"
                aria-label="Вид перевозки"
                className="flex flex-wrap gap-1 rounded-xl border-2 border-slate-300 bg-white p-1"
              >
                {(
                  [
                    { value: 'own', label: 'Свой транспорт' },
                    { value: 'hired', label: 'Наёмный перевозчик' },
                    { value: 'mixed', label: 'Смешанный' },
                  ] as const
                ).map((option) => {
                  const selected = (deal?.carrier_type ?? 'own') === option.value
                  return (
                    <button
                      key={option.value}
                      type="button"
                      role="radio"
                      aria-checked={selected}
                      disabled={!canEdit || scenarioMutation.isPending}
                      onClick={() =>
                        scenarioMutation.mutate({ carrier_type: option.value })
                      }
                      className={`flex min-h-12 items-center justify-center gap-2 rounded-lg px-3 py-2 text-sm transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
                        selected
                          ? 'bg-blue-600 font-semibold text-white shadow-sm hover:bg-blue-700'
                          : 'text-slate-700 hover:bg-blue-50 hover:text-blue-800'
                      }`}
                    >
                      <CarrierIcon kind={option.value} />
                      <span>{option.label}</span>
                      {selected && <span aria-hidden="true">✓</span>}
                    </button>
                  )
                })}
              </div>
            </div>
            {isOwnCarrier && (
              <div className="rounded-xl border-2 border-emerald-500 bg-emerald-50 p-3">
                <p className="text-sm font-semibold text-emerald-900">
                  Свой транспорт — выберите машину
                </p>
                <p className="mb-2 mt-0.5 text-xs text-emerald-800">
                  Нажмите на машину — она сразу добавится в раздел
                  «Назначенный транспорт» этого заказа, поля можно будет
                  поправить там. Требование из заявки при этом не меняется.
                </p>
                {dealQuery.data?.transport_summary && (
                  <p className="mb-2 rounded-lg border border-emerald-200 bg-white px-2.5 py-1.5 text-xs font-medium text-emerald-900">
                    {dealQuery.data.transport_summary}
                  </p>
                )}
                <FleetPicker
                  vehicles={fleetQuery.data ?? []}
                  loading={fleetQuery.isLoading}
                  disabled={!canEdit || fleetPickMutation.isPending}
                  pendingKey={
                    fleetPickMutation.isPending && fleetPickMutation.variables
                      ? fleetVehicleKey(fleetPickMutation.variables)
                      : null
                  }
                  onSelect={(vehicle) => {
                    setFleetMessage('')
                    setFleetError('')
                    setFleetWarning('')
                    fleetPickMutation.mutate(vehicle)
                  }}
                  onRemove={
                    canEdit
                      ? (vehicle) => fleetRemoveMutation.mutate(vehicle)
                      : undefined
                  }
                />
                {fleetQuery.isError && (
                  <p className="mt-2 text-sm text-red-600">
                    Не удалось загрузить список своего транспорта:{' '}
                    {getErrorMessage(fleetQuery.error)}
                  </p>
                )}
                {fleetMessage && (
                  <p
                    role="status"
                    className="mt-2 rounded-lg border border-emerald-300 bg-white px-2.5 py-1.5 text-sm text-emerald-800"
                  >
                    {fleetMessage}
                  </p>
                )}
                {fleetWarning && (
                  <p
                    role="status"
                    className="mt-2 rounded-lg border border-amber-300 bg-amber-50 px-2.5 py-1.5 text-sm font-medium text-amber-800"
                  >
                    ⚠ {fleetWarning}
                  </p>
                )}
                {fleetError && (
                  <p
                    role="alert"
                    className="mt-2 rounded-lg border border-red-300 bg-white px-2.5 py-1.5 text-sm text-red-700"
                  >
                    {fleetError}
                  </p>
                )}
              </div>
            )}
            <div className="flex flex-wrap gap-3">
            <ScenarioToggle
              pressed={deal?.has_expeditor ?? false}
              disabled={!canEdit || scenarioMutation.isPending}
              onToggle={() =>
                void handleHasExpeditorToggle(!(deal?.has_expeditor ?? false))
              }
              label="Есть экспедитор (ПЭ и ЭР)"
            />
            <ScenarioToggle
              pressed={deal?.takes_ownership ?? false}
              disabled={!canEdit || scenarioMutation.isPending}
              onToggle={() =>
                scenarioMutation.mutate({
                  takes_ownership: !(deal?.takes_ownership ?? false),
                })
              }
              label="Принимаем груз во владение"
            />
            </div>
          </div>
          {showExpeditorBlock && (
            <div className="mt-4 rounded-xl border-2 border-blue-500 bg-gradient-to-b from-blue-50 to-white p-4 shadow-sm">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <p className="flex items-center gap-2 text-base font-semibold text-slate-800">
                  <svg
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="1.8"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    viewBox="0 0 24 24"
                    className="h-5 w-5 text-blue-600"
                    aria-hidden="true"
                  >
                    <path d="M7 3h7l4 4v14H7z" />
                    <path d="M14 3v4h4" />
                    <path d="M10 13h5M10 17h5" />
                  </svg>
                  Экспедиторские документы
                </p>
                <div className="flex flex-col items-end gap-1.5">
                  <button
                    type="button"
                    disabled={!canEdit || syncExpeditorMutation.isPending}
                    onClick={() => {
                      // Сбрасываем прошлую окраску: пока идёт запрос, кнопка
                      // снова нейтральная, затем перекрасится по результату.
                      setSyncKind(null)
                      setSyncMessage('')
                      syncExpeditorMutation.mutate()
                    }}
                    className={`rounded-lg border-2 px-3 py-1.5 text-sm font-medium shadow-sm transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
                      syncKind === 'ok'
                        ? 'border-emerald-600 bg-emerald-50 text-emerald-800 hover:bg-emerald-100'
                        : syncKind === 'empty' || syncKind === 'error'
                          ? 'border-red-400 bg-red-50 text-red-700 hover:bg-red-100'
                          : 'border-blue-600 bg-white text-blue-700 hover:bg-blue-600 hover:text-white'
                    }`}
                  >
                    {syncExpeditorMutation.isPending ? (
                      <>
                        ⏳ Запрашиваем
                        <AnimatedDots />
                      </>
                    ) : (
                      'Получить из Saby'
                    )}
                  </button>
                  {syncMessage && (
                    <p
                      role="status"
                      className={`max-w-xs rounded-lg border px-2.5 py-1.5 text-right text-xs leading-snug ${
                        syncKind === 'ok'
                          ? 'border-emerald-300 bg-emerald-50 text-emerald-800'
                          : syncKind === 'error'
                            ? 'border-red-300 bg-red-50 text-red-700'
                            : syncKind === 'info'
                              ? 'border-blue-200 bg-blue-50 text-blue-800'
                              : 'border-amber-300 bg-amber-50 text-amber-800'
                      }`}
                    >
                      {syncMessage}
                    </p>
                  )}
                </div>
              </div>
              <div className="mt-3 flex flex-wrap items-center gap-2">
                <span className="text-sm font-medium text-slate-700">
                  Кто экспедитор в этом заказе:
                </span>
                <div
                  role="radiogroup"
                  aria-label="Кто экспедитор"
                  className="flex flex-wrap gap-1 rounded-xl border-2 border-slate-300 bg-white p-1"
                >
                  {(
                    [
                      { value: 'external', label: 'Внешняя компания' },
                      { value: 'us', label: 'Мы (Тахион)' },
                    ] as const
                  ).map((option) => {
                    const selected = (deal?.expeditor_side ?? '') === option.value
                    return (
                      <button
                        key={option.value}
                        type="button"
                        role="radio"
                        aria-checked={selected}
                        disabled={!canEdit || scenarioMutation.isPending}
                        onClick={() =>
                          scenarioMutation.mutate({
                            expeditor_side: option.value,
                          })
                        }
                        className={`flex min-h-11 items-center justify-center gap-2 rounded-lg px-3 py-2 text-sm transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
                          selected
                            ? 'bg-blue-600 font-semibold text-white shadow-sm hover:bg-blue-700'
                            : 'text-slate-700 hover:bg-blue-50 hover:text-blue-800'
                        }`}
                      >
                        <span>{option.label}</span>
                        {selected && <span aria-hidden="true">✓</span>}
                      </button>
                    )
                  })}
                </div>
                {deal?.expeditor_side && (
                  <button
                    type="button"
                    disabled={!canEdit || scenarioMutation.isPending}
                    onClick={() => scenarioMutation.mutate({ expeditor_side: '' })}
                    className="text-sm text-blue-600 hover:underline disabled:opacity-50"
                  >
                    Сбросить выбор
                  </button>
                )}
              </div>
              <div className="mt-3 space-y-2">
                {(['PE', 'ER'] as const).map((type) => {
                  const docs = (transportDocsQuery.data ?? []).filter(
                    (doc) => doc.doc_type === type,
                  )
                  const latest = docs[docs.length - 1]
                  const side = deal?.expeditor_side ?? ''
                  const directionHint =
                    side === 'external'
                      ? type === 'PE'
                        ? 'Мы отправляем экспедитору'
                        : 'От экспедитора нам'
                      : side === 'us'
                        ? type === 'PE'
                          ? 'От клиента нам'
                          : 'Мы отправляем клиенту'
                        : 'Любое направление из Saby'
                  return (
                    <div
                      key={type}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-blue-100 bg-white/80 px-3 py-2 text-sm"
                    >
                      <span>
                        <span className="block font-medium text-slate-800">
                          {TRANSPORT_DOC_LABELS[type]}
                        </span>
                        <span className="block text-xs text-slate-500">
                          {directionHint}
                        </span>
                      </span>
                      <span
                        className={`rounded-full px-2.5 py-1 text-xs font-semibold ${
                          latest
                            ? 'bg-emerald-100 text-emerald-800'
                            : 'bg-amber-100 text-amber-800'
                        }`}
                      >
                        {latest
                          ? `${docs.length} шт. · ${TRANSPORT_STATUS_LABELS[latest.status] ?? latest.status}`
                          : '— нет'}
                      </span>
                    </div>
                  )
                })}
              </div>
            </div>
          )}
          </div>
        </details>

        {canEdit && checklistQuery.data && !canComplete && (
          <p className="mt-1 text-xs text-slate-500">
            Не хватает заполненных разделов: {missingSections.join(', ')}
          </p>
        )}
        {statusError && (
          <p className="mt-1 text-sm text-red-600">{statusError}</p>
        )}
        {!canEdit && (
          <p className="mt-3 text-sm text-slate-500">
            Заказ доступен только для просмотра.
          </p>
        )}
      </div>

      {statusFocus && (
        <div
          className="flex flex-wrap items-center justify-between gap-3 rounded-xl border-2 px-4 py-3"
          style={{
            borderColor: statusColor,
            backgroundColor: `${statusColor}14`,
          }}
        >
          <div>
            <p className="font-semibold" style={{ color: statusColor }}>
              Сейчас: {statusFocus.title}
            </p>
            <p className="text-sm text-slate-600">{statusFocus.text}</p>
          </div>
          <button
            type="button"
            onClick={handleStatusFocus}
            className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-semibold text-white shadow-sm hover:bg-blue-700"
          >
            {statusFocus.button} →
          </button>
        </div>
      )}

      {canEdit && (
        <div className="flex items-stretch">
          <div
            {...getRootProps()}
            className={`min-w-0 flex-1 cursor-pointer rounded-l-2xl rounded-r-none border-2 border-r-0 p-5 text-center shadow-sm transition-colors ${
              isDragActive
                ? 'border-blue-600 bg-blue-100'
                : 'border-dashed border-blue-300 bg-blue-50 hover:border-blue-500 hover:bg-blue-100/60'
            }`}
          >
            <input {...getInputProps()} />
            <p className="text-base font-semibold text-slate-800">
              {isDragActive
                ? 'Отпустите файлы — разложим по разделам'
                : 'Перетащите сюда документы'}
            </p>
            <p className="mx-auto mt-1 max-w-2xl text-sm text-slate-600">
              Система сама распознает тип и разложит по разделам: водитель,
              транспорт, контрагенты, стоимость. Или перетащите файл сразу на
              нужную вкладку раздела ниже. Можно кидать несколько фото одного
              документа.
            </p>
            {pageDropMutation.isPending && (
              <p className="mt-2 text-sm font-medium text-blue-700">
                Распознаём и раскладываем…
              </p>
            )}
          </div>
          {/* Серая ручка во всю высоту зоны: вместе с полем это один блок —
              слева углы круглые, на стыке острые. */}
          <FilesDrawerTab
            count={documentsQuery.data?.length ?? 0}
            onOpen={() => toggleFilesDrawer(null)}
          />
        </div>
      )}
      {dropMessage && (
        <p className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800">
          {dropMessage}
        </p>
      )}
      {dropError && (
        <p className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-600">
          {dropError}
        </p>
      )}

      <DealFieldsPanel
        dealId={id}
        statusId={deal?.status_id ?? null}
        readOnly={!canEdit}
        documents={documentsQuery.data ?? []}
        onRefresh={refreshDealData}
        onOpenFilesDrawer={
          canEdit ? (tabKey) => toggleFilesDrawer(tabKey) : undefined
        }
      />

      <TransportDocumentsPanel
        dealId={id}
        readOnly={!canEdit}
        onOpenTab={(tab) =>
          navigate(`/deals/${id}?tab=${encodeURIComponent(tab)}`)
        }
      />


      <div className="flex flex-wrap items-center gap-2 rounded-lg border border-slate-200 bg-white p-3">
        {canEdit && (
          <button
            type="button"
            onClick={() => void exportChecklist()}
            className="rounded border border-slate-300 px-3 py-2 text-sm text-slate-700 hover:bg-slate-50"
          >
            Экспорт в CSV
          </button>
        )}
        <button
          type="button"
          onClick={() => void handleShare()}
          className="rounded border border-slate-300 px-3 py-2 text-sm text-slate-700 hover:bg-slate-50"
        >
          Поделиться
        </button>
        <button
          type="button"
          onClick={() => void copyPageLink()}
          className="rounded border border-slate-300 px-3 py-2 text-sm text-slate-700 hover:bg-slate-50"
        >
          {linkCopied ? 'Ссылка скопирована' : 'Копировать ссылку'}
        </button>
        {linkError && <span className="text-sm text-red-600">{linkError}</span>}
        {canDelete && (
          <span className="ml-auto">
            <button
              type="button"
              onClick={handleDeleteDeal}
              disabled={deleteDealMutation.isPending}
              className="rounded border border-red-200 px-3 py-2 text-sm text-red-600 hover:bg-red-50 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {deleteDealMutation.isPending ? 'Помещаем…' : 'В корзину'}
            </button>
          </span>
        )}
      </div>

      {typeMutation.isError && (
        <p className="rounded border border-red-200 bg-red-50 p-3 text-sm text-red-700">
          Не удалось изменить тип: {getErrorMessage(typeMutation.error)}
        </p>
      )}
      {tabMutation.isError && (
        <p className="rounded border border-red-200 bg-red-50 p-3 text-sm text-red-700">
          Не удалось изменить раздел: {getErrorMessage(tabMutation.error)}
        </p>
      )}
      {viewerError && (
        <p className="rounded border border-red-200 bg-red-50 p-3 text-sm text-red-700">
          {viewerError}
        </p>
      )}

      <FilesDrawer
        open={filesDrawerOpen}
        onClose={() => setFilesDrawerOpen(false)}
        documents={documentsQuery.data ?? []}
        tabFilter={filesDrawerTab}
        canEdit={canEdit}
        busy={tabMutation.isPending || typeMutation.isPending}
        documentTypes={documentTypes}
        onPreview={(document) => setViewerDocument(document)}
        onShowText={(document) => showOcrText(document)}
        onDelete={(document) => handleDeleteDocument(document)}
        onTabChange={(document, tab) =>
          tabMutation.mutate({ documentId: document.id, tab })
        }
        onTypeChange={(document, docType) =>
          typeMutation.mutate({ documentId: document.id, docType })
        }
      />

      {viewerDocument && (
        <DocumentViewer
          document={viewerDocument}
          onClose={() => setViewerDocument(null)}
        />
      )}

      {ocrText && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <div className="max-h-[80vh] w-full max-w-2xl overflow-hidden rounded-lg bg-white p-5 shadow-xl">
            <div className="flex items-center justify-between gap-4">
              <h2 className="text-lg font-semibold">Распознанный текст</h2>
              <button
                type="button"
                onClick={() => setOcrText(null)}
                className="rounded border border-slate-300 px-3 py-1 text-sm text-slate-700 hover:bg-slate-50"
              >
                Закрыть
              </button>
            </div>
            <pre className="mt-3 max-h-[60vh] overflow-auto whitespace-pre-wrap rounded bg-slate-50 p-3 text-sm">
              {ocrText.text}
            </pre>
          </div>
        </div>
      )}
    </section>
  )
}

