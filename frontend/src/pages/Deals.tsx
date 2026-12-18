import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { VisibilityState } from '@tanstack/react-table'
import { getErrorMessage } from '../api/client'
import { getCurrentUser } from '../api/auth'
import {
  createDeal,
  getDeals,
  getFleetVehicles,
  importSabyApplications,
  pickFleetVehicle,
  restoreDeal,
  updateDeal,
  type FleetVehicle,
} from '../api/deals'
import { listAssignableUsers } from '../api/users'
import { listStatuses } from '../api/statuses'
import {
  formatUploadedAt,
  type Deal,
  type Status,
} from '../api/types'
import { getMySettings, saveMySettings } from '../api/settings'
import AnimatedDots from '../components/AnimatedDots'
import FleetPicker, { fleetVehicleKey } from '../components/FleetPicker'
import UserCombobox from '../components/UserCombobox'
import { SmartDealsTable } from '../components/smart-table/SmartDealsTable'
import {
  createDefaultDealFilters,
  parseDealFilters,
  serializeDealFilters,
  type DealTableFilters,
} from '../components/smart-table/dealFilters'

// Крупный переключатель краткой настройки перевозки при создании заказа.
function CreateToggle({
  pressed,
  onToggle,
  label,
}: {
  pressed: boolean
  onToggle: () => void
  label: string
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={pressed}
      onClick={onToggle}
      className={`flex min-h-12 items-center gap-2.5 rounded-xl border-2 px-4 py-2.5 text-sm font-medium shadow-sm transition-colors ${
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

// Колонки, скрытые по умолчанию; профиль пользователя их переопределяет.
const DEFAULT_COLUMNS: VisibilityState = {
  updated_at: false,
  section_transportations: false,
  section_cargo: false,
  section_route: false,
  section_cost: false,
  section_events: false,
}

export default function Deals() {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [showForm, setShowForm] = useState(false)
  const [title, setTitle] = useState('')
  const [formError, setFormError] = useState('')
  const [dealDate, setDealDate] = useState(() =>
    new Date().toLocaleDateString('en-CA'),
  )
  const [managerId, setManagerId] = useState('')
  const [carrierType, setCarrierType] = useState<'own' | 'hired' | 'mixed'>('own')
  const [hasExpeditor, setHasExpeditor] = useState(false)
  const [takesOwnership, setTakesOwnership] = useState(false)
  const [chosenFleet, setChosenFleet] = useState<FleetVehicle | null>(null)
  const fleetQuery = useQuery({
    queryKey: ['fleet-vehicles'],
    queryFn: () => getFleetVehicles(),
    enabled: showForm && (carrierType === 'own' || carrierType === 'mixed'),
  })
  const currentUserQuery = useQuery({
    queryKey: ['current-user'],
    queryFn: getCurrentUser,
    staleTime: 5 * 60 * 1000,
  })
  const assignableQuery = useQuery({
    queryKey: ['assignable-users'],
    queryFn: listAssignableUsers,
    enabled: showForm,
  })
  const managerOptions = (() => {
    const list = assignableQuery.data ?? []
    const me = currentUserQuery.data
    if (me && !list.some((user) => user.id === me.id)) {
      return [
        {
          id: me.id,
          email: me.email,
          last_name: me.last_name ?? '',
          first_name: me.first_name ?? '',
          middle_name: me.middle_name ?? '',
          position: me.position ?? '',
        },
        ...list,
      ]
    }
    return list
  })()
  const managerValue =
    managerId || (currentUserQuery.data ? String(currentUserQuery.data.id) : '')
  // «Мои» и «Открытые» фильтруются уже в смарт-таблице.
  const [filters, setFilters] = useState<DealTableFilters>(() => createDefaultDealFilters())
  const [columnVisibility, setColumnVisibility] =
    useState<VisibilityState>(DEFAULT_COLUMNS)
  const hydratedRef = useRef(false)
  const saveTimerRef = useRef<number | undefined>(undefined)

  // Настройки отображения сохраняются в профиле пользователя на бэкенде.
  const settingsQuery = useQuery({
    queryKey: ['user-settings'],
    queryFn: getMySettings,
    staleTime: Infinity,
  })
  const settingsMutation = useMutation({
    mutationFn: saveMySettings,
    // Сервер возвращает объединённые настройки — кладём их в кеш,
    // чтобы возврат на страницу не откатил только что выбранные фильтры.
    onSuccess: (data) => queryClient.setQueryData(['user-settings'], data),
    // Ошибку сохранения не показываем поверх таблицы: фильтры продолжают
    // работать, а сервер можно будет поправить позже.
    onError: () => undefined,
  })

  // Восстанавливаем фильтры и колонки один раз после загрузки профиля.
  useEffect(() => {
    if (!settingsQuery.data || hydratedRef.current) return
    hydratedRef.current = true
    const saved = settingsQuery.data.deals
    if (saved?.filters) setFilters(parseDealFilters(saved.filters))
    if (saved?.columns)
      setColumnVisibility({
        ...DEFAULT_COLUMNS,
        ...saved.columns,
        // Владелец нужен всегда короткой колонкой, даже если раньше был скрыт.
        owner_email: true,
      })
  }, [settingsQuery.data])

  useEffect(() => () => window.clearTimeout(saveTimerRef.current), [])

  function persistSettings(
    nextFilters: DealTableFilters,
    nextColumns: VisibilityState,
  ): void {
    // Небольшая задержка не даёт сохранять настройки на каждую букву поиска.
    window.clearTimeout(saveTimerRef.current)
    saveTimerRef.current = window.setTimeout(() => {
      settingsMutation.mutate({
        deals: {
          filters: serializeDealFilters(nextFilters),
          columns: { ...nextColumns },
        },
      })
    }, 400)
  }

  function handleFiltersChange(next: DealTableFilters): void {
    setFilters(next)
    if (hydratedRef.current) persistSettings(next, columnVisibility)
  }

  function handleColumnsChange(next: VisibilityState): void {
    setColumnVisibility(next)
    if (hydratedRef.current) persistSettings(filters, next)
  }

  const dealsQuery = useQuery({
    queryKey: ['deals'],
    // Загружаем все сделки, чтобы фильтры в таблице работали без запросов.
    queryFn: () => getDeals({ mine: false, open: false }),
  })

  // Корзина: мягко удалённые заказы и их восстановление.
  const [showTrash, setShowTrash] = useState(false)
  const trashQuery = useQuery({
    queryKey: ['deals-trash'],
    queryFn: () => getDeals({ trash: true, mine: false, open: false }),
    enabled: showTrash,
  })
  const restoreMutation = useMutation({
    mutationFn: restoreDeal,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['deals'] })
      queryClient.invalidateQueries({ queryKey: ['deals-trash'] })
    },
  })

  const statusesQuery = useQuery({
    queryKey: ['statuses'],
    queryFn: () => listStatuses(),
    staleTime: 5 * 60 * 1000,
  })
  // Проверка Saby на новые заявки: новые документы становятся заказами NEW.
  const [sabyImportMessage, setSabyImportMessage] = useState('')
  const [sabyImportError, setSabyImportError] = useState('')
  const importSabyMutation = useMutation({
    mutationFn: importSabyApplications,
    onSuccess: (data) => {
      setSabyImportError('')
      setSabyImportMessage(
        data.created > 0
          ? `Из Saby импортировано новых заявок: ${data.created} (заказы отмечены бейджиком «новый», без назначенного).`
          : `Новых заявок в Saby нет (найдено: ${data.found}, уже в системе: ${data.skipped}).`,
      )
      queryClient.invalidateQueries({ queryKey: ['deals'] })
    },
    onError: (error: unknown) => {
      setSabyImportMessage('')
      setSabyImportError(getErrorMessage(error))
    },
  })

  const rollbackMutation = useMutation({
    mutationFn: ({ dealId, statusId }: { dealId: number; statusId: number }) =>
      updateDeal(dealId, { status_id: statusId }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['deals'] })
      queryClient.invalidateQueries({ queryKey: ['deal'] })
    },
  })

  function handleRollback(deal: Deal, prev: Status): void {
    if (
      window.confirm(
        `Вернуть заказ «${deal.title}» в статус «${prev.name}»?`,
      )
    ) {
      rollbackMutation.mutate({ dealId: deal.id, statusId: prev.id })
    }
  }

  const createMutation = useMutation({
    mutationFn: createDeal,
    onSuccess: async (deal) => {
      // Выбранная в форме машина своего транспорта сразу уходит в заказ.
      if (chosenFleet && (carrierType === 'own' || carrierType === 'mixed')) {
        try {
          await pickFleetVehicle(deal.id, chosenFleet.values)
        } catch {
          // Заказ уже создан: машину можно добрать в карточке заказа.
        }
      }
      queryClient.invalidateQueries({ queryKey: ['deals'] })
      queryClient.invalidateQueries({ queryKey: ['fleet-vehicles'] })
      setShowForm(false)
      setTitle('')
      setDealDate(new Date().toLocaleDateString('en-CA'))
      setManagerId('')
      setCarrierType('own')
      setHasExpeditor(false)
      setTakesOwnership(false)
      setChosenFleet(null)
      setFormError('')
    },
    onError: (error: unknown) => setFormError(getErrorMessage(error)),
  })

  function handleSubmit(event: FormEvent<HTMLFormElement>): void {
    event.preventDefault()
    createMutation.mutate({
      title,
      carrier_type: carrierType,
      has_expeditor: hasExpeditor,
      takes_ownership: takesOwnership,
      created_at: dealDate ? `${dealDate}T12:00:00` : undefined,
      assigned_to_id: managerValue ? Number(managerValue) : undefined,
    })
  }

  return (
    <section className="relative left-1/2 w-[min(1500px,96vw)] -translate-x-1/2">
      <div>
        <h1 className="text-2xl font-semibold">Заказы</h1>
        <p className="mt-1 text-sm text-slate-500">
          Поиск, сортировка, фильтры и настройка колонок.
        </p>
        <div className="mt-3 flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => setShowForm(true)}
            className="rounded bg-blue-600 px-4 py-2 font-medium text-white hover:bg-blue-700"
          >
            Создать заказ
          </button>
          <button
            type="button"
            onClick={() => setShowTrash((value) => !value)}
            className={
              showTrash
                ? 'rounded border-2 border-slate-800 bg-slate-800 px-4 py-2 font-medium text-white hover:bg-slate-700'
                : 'rounded border-2 border-slate-300 bg-white px-4 py-2 font-medium text-slate-700 hover:bg-slate-50'
            }
          >
            {showTrash ? 'К заказам' : 'Корзина'}
          </button>
          {!showTrash && (
            <button
              type="button"
              disabled={importSabyMutation.isPending}
              onClick={() => {
                setSabyImportMessage('')
                setSabyImportError('')
                importSabyMutation.mutate()
              }}
              className="rounded border-2 border-emerald-600 bg-emerald-50 px-4 py-2 font-medium text-emerald-700 hover:bg-emerald-600 hover:text-white disabled:cursor-not-allowed disabled:opacity-50"
            >
              {importSabyMutation.isPending ? (
                <>
                  ⏳ Проверяем Saby
                  <AnimatedDots />
                </>
              ) : (
                'Обновить из Saby'
              )}
            </button>
          )}
        </div>
        {sabyImportMessage && (
          <p
            role="status"
            className="mt-2 rounded-lg border border-emerald-300 bg-emerald-50 px-3 py-2 text-sm text-emerald-800"
          >
            {sabyImportMessage}
          </p>
        )}
        {sabyImportError && (
          <p
            role="alert"
            className="mt-2 rounded-lg border border-red-300 bg-red-50 px-3 py-2 text-sm text-red-700"
          >
            Не удалось проверить Saby: {sabyImportError}
          </p>
        )}
      </div>

      {showTrash && (
        <div className="mt-6 space-y-2">
          {trashQuery.isLoading && (
            <p className="text-slate-600">Загрузка корзины…</p>
          )}
          {trashQuery.isError && (
            <p className="text-red-600">{getErrorMessage(trashQuery.error)}</p>
          )}
          {!trashQuery.isLoading &&
            (trashQuery.data?.length ?? 0) === 0 && (
              <p className="rounded-lg border border-slate-200 bg-white p-6 text-slate-600">
                Корзина пуста — удалённые заказы появятся здесь и не
                пропадут окончательно.
              </p>
            )}
          {trashQuery.data?.map((deal) => (
            <div
              key={deal.id}
              className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200 bg-white p-4"
            >
              <div>
                <p className="font-medium text-slate-900">{deal.title}</p>
                <p className="mt-0.5 text-xs text-slate-500">
                  В корзине с{' '}
                  {deal.deleted_at ? formatUploadedAt(deal.deleted_at) : '—'}
                </p>
              </div>
              <button
                type="button"
                disabled={restoreMutation.isPending}
                onClick={() => restoreMutation.mutate(deal.id)}
                className="rounded-lg border-2 border-emerald-600 bg-emerald-50 px-4 py-2 text-sm font-semibold text-emerald-700 hover:bg-emerald-600 hover:text-white disabled:cursor-not-allowed disabled:opacity-50"
              >
                Восстановить
              </button>
            </div>
          ))}
          {restoreMutation.isError && (
            <p className="text-sm text-red-600">
              Не удалось восстановить заказ:{' '}
              {getErrorMessage(restoreMutation.error)}
            </p>
          )}
        </div>
      )}

      {!showTrash && showForm && (
        <form
          onSubmit={handleSubmit}
          className="mt-4 space-y-4 rounded-lg border border-slate-200 bg-white p-6"
        >
          <div className="flex flex-wrap items-end gap-3">
            <label className="block min-w-52 flex-1">
              <span className="text-sm font-medium text-slate-700">Название</span>
              <input
                required
                value={title}
                onChange={(event) => setTitle(event.target.value)}
                className="mt-1 w-full rounded border border-slate-300 px-3 py-2 outline-none focus:border-blue-500"
              />
            </label>
            <label className="block w-44">
              <span className="text-sm font-medium text-slate-700">
                Дата заказа
              </span>
              <input
                type="date"
                required
                value={dealDate}
                onChange={(event) => setDealDate(event.target.value)}
                className="mt-1 w-full rounded border border-slate-300 px-3 py-2 outline-none focus:border-blue-500"
              />
            </label>
            <label className="block min-w-52 flex-1">
              <span className="text-sm font-medium text-slate-700">
                Менеджер
              </span>
              <UserCombobox
                className="mt-1"
                users={managerOptions}
                value={managerValue ? Number(managerValue) : null}
                allowEmpty={false}
                onChange={(userId) =>
                  setManagerId(userId != null ? String(userId) : '')
                }
              />
            </label>
          </div>
          <div>
            <span className="text-sm font-medium text-slate-700">
              Настройки перевозки
            </span>
            <span className="ml-2 text-xs text-slate-500">
              можно пропустить — останутся значения по умолчанию
            </span>
            <div
              role="radiogroup"
              aria-label="Вид перевозки"
              className="mt-2 flex flex-wrap gap-1 rounded-xl border-2 border-slate-300 bg-white p-1"
            >
              {(
                [
                  { value: 'own', label: 'Свой транспорт' },
                  { value: 'hired', label: 'Наёмный перевозчик' },
                  { value: 'mixed', label: 'Смешанный' },
                ] as const
              ).map((option) => {
                const selected = carrierType === option.value
                return (
                  <button
                    key={option.value}
                    type="button"
                    role="radio"
                    aria-checked={selected}
                    onClick={() => setCarrierType(option.value)}
                    className={`flex min-h-11 flex-1 items-center justify-center gap-2 rounded-lg px-3 py-2 text-sm transition-colors ${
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
            <div className="mt-3 flex flex-wrap gap-2">
              <CreateToggle
                pressed={hasExpeditor}
                onToggle={() => setHasExpeditor((value) => !value)}
                label="Есть экспедитор (ПЭ и ЭР)"
              />
              <CreateToggle
                pressed={takesOwnership}
                onToggle={() => setTakesOwnership((value) => !value)}
                label="Принимаем груз во владение"
              />
            </div>
            {(carrierType === 'own' || carrierType === 'mixed') && (
              <div className="mt-3 rounded-xl border-2 border-emerald-500 bg-emerald-50 p-3">
                <p className="text-sm font-semibold text-emerald-900">
                  Свой транспорт — выберите машину
                </p>
                <p className="mb-2 mt-0.5 text-xs text-emerald-800">
                  Необязательно: выбранная машина сразу появится в разделе
                  «Назначенный транспорт» созданного заказа.
                </p>
                <FleetPicker
                  vehicles={fleetQuery.data ?? []}
                  loading={fleetQuery.isLoading}
                  selectedKey={
                    chosenFleet ? fleetVehicleKey(chosenFleet) : null
                  }
                  onSelect={(vehicle) =>
                    setChosenFleet((prev) =>
                      prev && fleetVehicleKey(prev) === fleetVehicleKey(vehicle)
                        ? null
                        : vehicle,
                    )
                  }
                  onRemove={() => setChosenFleet(null)}
                />
                {fleetQuery.isError && (
                  <p className="mt-2 text-sm text-red-600">
                    Не удалось загрузить список своего транспорта:{' '}
                    {getErrorMessage(fleetQuery.error)}
                  </p>
                )}
              </div>
            )}
          </div>
          {formError && <p className="text-sm text-red-600">{formError}</p>}
          <div className="flex gap-3">
            <button
              type="submit"
              disabled={createMutation.isPending}
              className="rounded bg-blue-600 px-4 py-2 font-medium text-white hover:bg-blue-700 disabled:opacity-50"
            >
              {createMutation.isPending ? 'Создаём…' : 'Создать'}
            </button>
            <button
              type="button"
              onClick={() => setShowForm(false)}
              className="rounded border border-slate-300 px-4 py-2 text-slate-700"
            >
              Отмена
            </button>
          </div>
        </form>
      )}

      {dealsQuery.isError && (
        <p className="mt-6 text-red-600">{getErrorMessage(dealsQuery.error)}</p>
      )}
      {rollbackMutation.isError && (
        <p className="mt-2 text-sm text-red-600">
          Не удалось откатить статус:{' '}
          {getErrorMessage(rollbackMutation.error)}
        </p>
      )}

      {!dealsQuery.isError && !showTrash && (
        <SmartDealsTable
          deals={dealsQuery.data ?? []}
          loading={dealsQuery.isLoading}
          filters={filters}
          onFiltersChange={handleFiltersChange}
          columnVisibility={columnVisibility}
          onColumnVisibilityChange={handleColumnsChange}
          onOpen={(id) => navigate(`/deals/${id}`)}
          onOpenTab={(id, tab) =>
            navigate(`/deals/${id}?tab=${encodeURIComponent(tab)}`)
          }
          onOpenProblems={(id, tab) =>
            navigate(
              `/deals/${id}?${tab ? `tab=${encodeURIComponent(tab)}&` : ''}problems=1`,
            )
          }
          statuses={statusesQuery.data ?? []}
          onRollback={handleRollback}
        />
      )}
    </section>
  )
}
