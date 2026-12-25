import { useState } from 'react'
import type { FleetVehicle } from '../api/deals'

// Ключ машины для сравнения «выбрана/добавляется»: госномер, иначе VIN.
export function fleetVehicleKey(vehicle: FleetVehicle): string {
  return (vehicle.plate || vehicle.vin || vehicle.label || '').trim()
}

// Неподходящие и неполные карточки не показываем в основном списке —
// они складываются в блок ниже. Выбранная/уже добавленная машина остаётся
// на месте, чтобы её можно было убрать крестиком.
function isUnsuitable(vehicle: FleetVehicle, selectedKey: string | null): boolean {
  const key = fleetVehicleKey(vehicle)
  if (key === selectedKey || vehicle.in_deal) return false
  if (vehicle.requirement_warning) return true
  return !(vehicle.plate || vehicle.vin || vehicle.brand)
}

interface FleetPickerProps {
  vehicles: FleetVehicle[]
  loading?: boolean
  // Клик по машине. В карточке заказа машина добавляется сразу,
  // в форме создания — только запоминается до создания заказа.
  onSelect: (vehicle: FleetVehicle) => void
  // Выбранная машина в режиме выбора (форма создания).
  selectedKey?: string | null
  // Машина, которая сейчас добавляется (карточка заказа).
  pendingKey?: string | null
  disabled?: boolean
  // Снять уже выбранную/добавленную машину (крестик на карточке):
  // в форме создания — отменяет выбор, в заказе — убирает строку транспорта.
  onRemove?: (vehicle: FleetVehicle) => void
}

// Список своего транспорта: известные машины компании (или примеры, пока
// настоящих нет). Клик по машине — и она в заказе/выбрана, без ручного ввода.
export default function FleetPicker({
  vehicles,
  loading = false,
  onSelect,
  selectedKey = null,
  pendingKey = null,
  disabled = false,
  onRemove,
}: FleetPickerProps) {
  const [showHidden, setShowHidden] = useState(false)
  if (loading) {
    return <p className="text-sm text-slate-500">Загружаем свой транспорт…</p>
  }
  if (vehicles.length === 0) {
    return (
      <p className="text-sm text-slate-500">
        Своего транспорта пока нет — добавьте машину вручную в разделе
        «Транспорт» ниже, она появится в этом списке для следующих заказов.
      </p>
    )
  }
  const hidden = vehicles.filter((v) => isUnsuitable(v, selectedKey))
  const shown = showHidden ? vehicles : vehicles.filter((v) => !isUnsuitable(v, selectedKey))

  return (
    <div>
      <div className="flex flex-wrap gap-2">
      {shown.map((vehicle) => {
        const key = fleetVehicleKey(vehicle)
        const selected = selectedKey != null && selectedKey === key
        const pending = pendingKey != null && pendingKey === key
        const alreadyInDeal = vehicle.in_deal && !selected
        // Выбранная (или уже в заказе) машина выглядит полупрозрачной —
        // как недоступная для повторного выбора; крестик на ней отменяет выбор.
        const showRemove =
          !!onRemove &&
          (selected || (alreadyInDeal && !!vehicle.row_id))
        return (
          <div key={key || vehicle.label} className="relative w-60 shrink-0">
            <button
              type="button"
              disabled={disabled || pending || alreadyInDeal}
              onClick={() => onSelect(vehicle)}
              aria-pressed={selected || undefined}
              className={`w-full rounded-xl border-2 px-3 py-2 text-left shadow-sm transition-opacity transition-colors disabled:cursor-not-allowed ${
                selected
                  ? 'border-blue-500 bg-blue-100/60 text-slate-800 opacity-70 hover:bg-blue-100/60'
                  : alreadyInDeal
                    ? 'border-slate-300 bg-slate-100/60 text-slate-500 opacity-70'
                    : 'border-slate-300 bg-white text-slate-800 hover:border-blue-500 hover:bg-blue-50 disabled:opacity-60'
              } ${showRemove ? 'pr-9' : ''}`}
            >
              <span className="block truncate text-sm font-semibold">
                {vehicle.label || 'Машина без названия'}
                {selected && ' ✓'}
                {pending && ' · добавляем…'}
              </span>
              <span className="mt-0.5 block truncate text-xs text-slate-500">
                {[vehicle.type, vehicle.vin ? `VIN ${vehicle.vin}` : '']
                  .filter(Boolean)
                  .join(' · ') || 'Свой транспорт'}
              </span>
              <span className="mt-1 flex flex-wrap gap-1">
                {vehicle.example && (
                  <span className="rounded-full bg-amber-100 px-1.5 py-0.5 text-[11px] font-semibold text-amber-800">
                    пример
                  </span>
                )}
                {vehicle.in_deal && (
                  <span className="rounded-full bg-emerald-100 px-1.5 py-0.5 text-[11px] font-semibold text-emerald-800">
                    уже в заказе
                  </span>
                )}
                {vehicle.requirement_warning ? (
                  <span
                    className="rounded-full bg-amber-100 px-1.5 py-0.5 text-[11px] font-semibold text-amber-800"
                    title={vehicle.requirement_warning}
                  >
                    ⚠ не соответствует требованию
                  </span>
                ) : (
                  vehicle.meets_requirement && (
                    <span className="rounded-full bg-emerald-100 px-1.5 py-0.5 text-[11px] font-semibold text-emerald-800">
                      ✓ соответствует требованию
                    </span>
                  )
                )}
              </span>
              {vehicle.requirement_warning && (
                <span
                  className="mt-1 block text-[11px] leading-snug text-amber-700"
                  title={vehicle.requirement_warning}
                >
                  ⚠ {vehicle.requirement_warning.split('\n')[0]}
                </span>
              )}
            </button>
            {showRemove && (
              <button
                type="button"
                aria-label={`Убрать машину «${vehicle.label || vehicle.plate}»`}
                title="Убрать выбранный транспорт"
                disabled={disabled}
                onClick={(event) => {
                  event.stopPropagation()
                  onRemove?.(vehicle)
                }}
                className="absolute right-1.5 top-1.5 flex h-6 w-6 items-center justify-center rounded-full border border-red-300 bg-white/90 text-sm font-black leading-none text-red-600 shadow-sm transition-colors hover:bg-red-600 hover:text-white disabled:cursor-not-allowed disabled:opacity-50"
              >
                ×
              </button>
            )}
          </div>
        )
      })}
      </div>
      {hidden.length > 0 && (
        <button
          type="button"
          onClick={() => setShowHidden((v) => !v)}
          className="mt-2 text-sm text-slate-500 underline"
          aria-expanded={showHidden}
        >
          Скрыто неподходящих/неполных: {hidden.length} —{' '}
          {showHidden ? 'свернуть' : 'показать'}
        </button>
      )}
    </div>
  )
}
