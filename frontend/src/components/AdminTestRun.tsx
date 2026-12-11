import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { getErrorMessage } from '../api/client'
import {
  getTestRun,
  startTestRun,
  type TestRunJob,
  type TestRunState,
} from '../api/testRun'

// Текст строки состояния прогона.
function statusLine(state: TestRunState | undefined): string {
  if (!state) return 'Загрузка статуса…'
  const job = state.job
  if (job.status === 'running') {
    const progress = job.total_deals
      ? ` · ${job.processed_deals}/${job.total_deals}`
      : ''
    return `Идёт прогон${progress}: ${job.current_deal_title || 'подготовка'}`
  }
  if (job.status === 'done') {
    const errors = job.deals.filter((deal) => deal.state === 'error').length
    return errors
      ? `Прогон завершён, заказов с ошибкой: ${errors}`
      : `Прогон завершён: ${job.total_deals} заказов`
  }
  if (job.status === 'error') return job.error || 'Прогон остановлен'
  return 'Готов к запуску'
}

// Подробности текущего шага для работающего прогона.
function currentStep(job: TestRunJob): string {
  if (job.status !== 'running') return ''
  const document =
    job.current_document_index && job.current_document_total
      ? ` (${job.current_document_index}/${job.current_document_total})`
      : ''
  const stage =
    job.current_stage === 'ocr'
      ? 'Распознавание'
      : job.current_stage === 'fields'
        ? 'Поля'
        : ''
  const parts = [stage, job.current_document && `${job.current_document}${document}`]
  return parts.filter(Boolean).join(': ')
}

// Кнопка тестового прогона внутри меню «Администрирование».
export default function AdminTestRun() {
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: ['admin-test-run'],
    queryFn: getTestRun,
    refetchInterval: (query) =>
      query.state.data?.job.status === 'running' ? 2000 : false,
  })
  const mutation = useMutation({
    mutationFn: startTestRun,
    onSuccess: (data) => {
      queryClient.setQueryData(['admin-test-run'], data)
    },
  })

  const state = query.data
  const job = state?.job
  const deals = state?.targets ?? []
  const documentTotal = deals.reduce(
    (sum, deal) => sum + deal.document_count,
    0,
  )
  const running = job?.status === 'running' || mutation.isPending
  const errors = job?.deals.filter((deal) => deal.state === 'error') ?? []
  const extracted = job?.deals.reduce(
    (sum, deal) => sum + deal.extracted_fields,
    0,
  )
  const rolledBack =
    job?.deals.filter((deal) => deal.rolled_back).length ?? 0
  const typeChanges =
    job?.deals.reduce((sum, deal) => sum + deal.type_changes, 0) ?? 0
  const showResults =
    job != null && job.deals.length > 0 && job.status !== 'running'

  const deepseekWarning = !state
    ? ''
    : !state.deepseek.configured
      ? 'Не задан DEEPSEEK_API_KEY — поля не заполнятся.'
      : state.deepseek.retry_in > 0
        ? `DeepSeek на паузе после ошибки, повтор через ~${Math.ceil(
            state.deepseek.retry_in / 60,
          )} мин. Поля могут не заполниться.`
        : ''

  function handleStart(): void {
    const count = deals.length || 13
    const documents = documentTotal ? ` (${documentTotal} документов)` : ''
    const confirmed = window.confirm(
      `Переобработать ${count} тестовых заказов${documents}?\n\n` +
        'Файлы и ручные значения сохранятся, но распознавание, типы и поля ' +
        'будут собраны заново.',
    )
    if (confirmed) {
      mutation.mutate()
    }
  }

  const percent = job?.total_deals
    ? Math.round((job.processed_deals / job.total_deals) * 100)
    : 0

  return (
    <div className="mt-1 border-t border-slate-100 px-3 py-2">
      <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
        Тестовый прогон 1–13
      </p>
      <p className="mt-1 text-xs text-slate-500">
        {deals.length
          ? `${deals.length} заказов · ${documentTotal} документов`
          : 'Тестовые заказы не найдены'}
      </p>

      {job?.status === 'running' && (
        <div className="mt-2">
          <div className="h-1.5 rounded bg-slate-100">
            <div
              className="h-1.5 rounded bg-blue-600 transition-all"
              style={{ width: `${percent}%` }}
            />
          </div>
        </div>
      )}

      <button
        type="button"
        role="menuitem"
        onClick={handleStart}
        disabled={running || !deals.length}
        className="mt-2 w-full rounded bg-blue-600 px-3 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:bg-slate-300"
      >
        {running ? 'Прогон выполняется…' : 'Запустить прогон'}
      </button>

      <p className="mt-2 text-xs text-slate-600">{statusLine(state)}</p>
      {running && (
        <p className="mt-1 truncate text-xs text-slate-500" title={currentStep(job!)}>
          {currentStep(job!) || job?.current_message}
        </p>
      )}

      {job?.status === 'done' && (
        <p className="mt-1 text-xs text-slate-500">
          Записей полей: {extracted}
          {typeChanges > 0 && ` · типов изменено: ${typeChanges}`}
          {errors.length > 0 && ` · ошибок: ${errors.length}`}
        </p>
      )}
      {job?.status === 'done' && rolledBack > 0 && (
        <p className="mt-1 text-xs text-amber-700">
          Прежние поля сохранены из-за сбоя модели: {rolledBack}{' '}
          {rolledBack === 1 ? 'заказ' : 'заказов'}
        </p>
      )}
      {showResults && (
        <div className="mt-2 max-h-64 overflow-y-auto rounded border border-slate-100">
          {job!.deals.map((deal) => (
            <div
              key={deal.id}
              className="border-b border-slate-100 px-2 py-1.5 last:border-b-0"
            >
              <div className="flex items-center justify-between gap-2">
                <span
                  className="truncate text-xs text-slate-700"
                  title={deal.title}
                >
                  {deal.title}
                </span>
                <span
                  className={
                    deal.state === 'error'
                      ? 'shrink-0 text-xs text-red-600'
                      : deal.rolled_back
                        ? 'shrink-0 text-xs text-amber-700'
                        : 'shrink-0 text-xs text-slate-500'
                  }
                >
                  {deal.state === 'error'
                    ? 'ошибка'
                    : deal.rolled_back
                      ? 'поля сохранены'
                      : `${deal.extracted_fields} полей`}
                </span>
              </div>
              <p className="mt-0.5 text-[11px] text-slate-500">
                {deal.documents ?? 0} док.
                {deal.type_changes > 0 && ` · типов изменено: ${deal.type_changes}`}
                {deal.restored_manual > 0 && ` · ручных: ${deal.restored_manual}`}
                {deal.documents_failed > 0 && ` · OCR ошибок: ${deal.documents_failed}`}
              </p>
              {deal.error && (
                <p className="mt-0.5 break-words text-[11px] text-red-600">
                  {deal.error}
                </p>
              )}
            </div>
          ))}
        </div>
      )}
      {job?.status === 'done' && errors.length > 0 && (
        <p className="mt-1 text-xs text-red-600" title={errors.map((deal) => deal.title).join(', ')}>
          {errors
            .slice(0, 2)
            .map((deal) => `${deal.title}: ${deal.error ?? 'ошибка'}`)
            .join('; ')}
          {errors.length > 2 && ` и ещё ${errors.length - 2}`}
        </p>
      )}

      {deepseekWarning && (
        <p className="mt-2 rounded bg-amber-50 px-2 py-1 text-xs text-amber-700">
          {deepseekWarning}
        </p>
      )}
      {mutation.isError && (
        <p className="mt-2 rounded bg-red-50 px-2 py-1 text-xs text-red-700">
          {getErrorMessage(mutation.error)}
        </p>
      )}
      {query.isError && !mutation.isError && (
        <p className="mt-2 rounded bg-red-50 px-2 py-1 text-xs text-red-700">
          {getErrorMessage(query.error)}
        </p>
      )}
    </div>
  )
}
