import { useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { getErrorMessage } from '../api/client'
import {
  createDeal,
  deleteDeal,
  getDeals,
} from '../api/deals'
import {
  getDealStatusClass,
  getDealStatusLabel,
  SECTION_TABS,
} from '../api/types'

// Переключатель фильтра со встроенной подписью.
function FilterToggle({
  label,
  checked,
  onChange,
}: {
  label: string
  checked: boolean
  onChange: (value: boolean) => void
}) {
  return (
    <label className="flex cursor-pointer items-center gap-2 text-sm text-slate-700">
      <input
        type="checkbox"
        checked={checked}
        onChange={(event) => onChange(event.target.checked)}
        className="sr-only"
      />
      <span
        aria-hidden="true"
        className={`relative h-5 w-9 rounded-full transition-colors ${
          checked ? 'bg-blue-600' : 'bg-slate-300'
        }`}
      >
        <span
          className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition-transform ${
            checked ? 'translate-x-4' : 'translate-x-0.5'
          }`}
        />
      </span>
      {label}
    </label>
  )
}

export default function Deals() {
  const queryClient = useQueryClient()
  const [showForm, setShowForm] = useState(false)
  const [title, setTitle] = useState('')
  const [formError, setFormError] = useState('')
  // По умолчанию показываем только свои открытые сделки.
  const [mineOnly, setMineOnly] = useState(true)
  const [openOnly, setOpenOnly] = useState(true)

  const dealsQuery = useQuery({
    queryKey: ['deals', mineOnly, openOnly],
    queryFn: () => getDeals({ mine: mineOnly, open: openOnly }),
  })
  const createMutation = useMutation({
    mutationFn: createDeal,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['deals'] })
      setShowForm(false)
      setTitle('')
      setFormError('')
    },
    onError: (error: unknown) => setFormError(getErrorMessage(error)),
  })

  const deleteMutation = useMutation({
    mutationFn: deleteDeal,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['deals'] })
    },
  })

  function handleSubmit(event: FormEvent<HTMLFormElement>): void {
    event.preventDefault()
    createMutation.mutate({ title })
  }

  if (dealsQuery.isLoading) {
    return <p className="text-slate-600">Загрузка сделок…</p>
  }

  if (dealsQuery.isError) {
    return <p className="text-red-600">{getErrorMessage(dealsQuery.error)}</p>
  }

  return (
    <section>
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">Сделки</h1>
          <div className="mt-3 flex flex-wrap items-center gap-5">
            <FilterToggle
              label="Мои"
              checked={mineOnly}
              onChange={setMineOnly}
            />
            <FilterToggle
              label="Открытые"
              checked={openOnly}
              onChange={setOpenOnly}
            />
          </div>
        </div>
        <button
          type="button"
          onClick={() => setShowForm(true)}
          className="rounded bg-blue-600 px-4 py-2 font-medium text-white hover:bg-blue-700"
        >
          Создать сделку
        </button>
      </div>

      {showForm && (
        <form
          onSubmit={handleSubmit}
          className="mt-4 space-y-4 rounded-lg border border-slate-200 bg-white p-6"
        >
          <label className="block">
            <span className="text-sm font-medium text-slate-700">Название</span>
            <input
              required
              value={title}
              onChange={(event) => setTitle(event.target.value)}
              className="mt-1 w-full rounded border border-slate-300 px-3 py-2 outline-none focus:border-blue-500"
            />
          </label>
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

      <div className="mt-6 space-y-3">
        {dealsQuery.data?.length === 0 && (
          <p className="text-slate-600">Сделок по выбранным фильтрам нет.</p>
        )}
        {dealsQuery.data?.map((deal) => (
          <article
            key={deal.id}
            className="flex flex-col rounded-lg border border-slate-200 bg-white p-4"
          >
            <div className="flex flex-wrap items-center gap-3">
              <Link
                to={`/deals/${deal.id}`}
                className="font-medium text-blue-600 hover:underline"
              >
                {deal.title}
              </Link>
              <span className={getDealStatusClass(deal.status)}>
                {getDealStatusLabel(deal.status)}
              </span>
            </div>
            <p className="mt-1 text-xs text-slate-500">
              {deal.is_owner ? 'Ваша сделка' : `Создана: ${deal.owner_email || 'другим пользователем'}`}
            </p>
            <div className="mt-3 flex flex-wrap gap-1.5">
              {SECTION_TABS.map((tab) => {
                const count = deal.tab_counts?.[tab.key] ?? 0
                return (
                  <span
                    key={tab.key}
                    title={`Записей в разделе «${tab.label}»: ${count}`}
                    className={
                      count > 0
                        ? 'rounded bg-green-100 px-1.5 py-0.5 text-xs font-medium text-green-800'
                        : 'rounded bg-slate-100 px-1.5 py-0.5 text-xs text-slate-500'
                    }
                  >
                    {tab.label} ({count})
                  </span>
                )
              })}
              {(() => {
                const otherCount = deal.other_count ?? 0
                return (
                  <span
                    title={`Документов с типом «Другое»: ${otherCount}`}
                    className={
                      otherCount > 0
                        ? 'rounded bg-red-100 px-1.5 py-0.5 text-xs font-medium text-red-700'
                        : 'rounded bg-slate-100 px-1.5 py-0.5 text-xs text-slate-500'
                    }
                  >
                    Другое ({otherCount})
                  </span>
                )
              })()}
            </div>
            {deal.is_owner && (
              <button
                type="button"
                onClick={() => deleteMutation.mutate(deal.id)}
                className="mt-3 self-end text-sm text-red-600 hover:underline"
              >
                Удалить
              </button>
            )}
          </article>
        ))}
      </div>
    </section>
  )
}
