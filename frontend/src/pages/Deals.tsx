import { useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { getErrorMessage } from '../api/client'
import { createDeal, deleteDeal, getDeals } from '../api/deals'
import { SmartDealsTable } from '../components/smart-table/SmartDealsTable'
import {
  createDefaultDealFilters,
  type DealTableFilters,
} from '../components/smart-table/dealFilters'

export default function Deals() {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [showForm, setShowForm] = useState(false)
  const [title, setTitle] = useState('')
  const [formError, setFormError] = useState('')
  // «Мои» и «Открытые» фильтруются уже в смарт-таблице.
  const [filters, setFilters] = useState<DealTableFilters>(() => createDefaultDealFilters())

  const dealsQuery = useQuery({
    queryKey: ['deals'],
    // Загружаем все сделки, чтобы фильтры в таблице работали без запросов.
    queryFn: () => getDeals({ mine: false, open: false }),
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

  return (
    <section>
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">Сделки</h1>
          <p className="mt-1 text-sm text-slate-500">
            Поиск, сортировка, фильтры и настройка колонок.
          </p>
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

      {dealsQuery.isError && (
        <p className="mt-6 text-red-600">{getErrorMessage(dealsQuery.error)}</p>
      )}

      {deleteMutation.isError && (
        <p className="mt-3 text-sm text-red-600">
          {getErrorMessage(deleteMutation.error)}
        </p>
      )}

      {!dealsQuery.isError && (
        <SmartDealsTable
          deals={dealsQuery.data ?? []}
          loading={dealsQuery.isLoading}
          filters={filters}
          onFiltersChange={setFilters}
          onOpen={(id) => navigate(`/deals/${id}`)}
          onOpenTab={(id, tab) =>
            navigate(`/deals/${id}?tab=${encodeURIComponent(tab)}`)
          }
          onDelete={(id) => deleteMutation.mutate(id)}
        />
      )}
    </section>
  )
}
