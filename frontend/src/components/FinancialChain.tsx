import type { FinancialChainStep } from '../api/types'

// Одна строка подсказки: какие документы закрывают шаг.
function stepTitle(step: FinancialChainStep): string {
  if (step.status === 'done') {
    return `${step.label}: есть (${step.count})\n${step.filenames.join('\n')}`
  }
  return `${step.label}: документа нет`
}

// Компактный индикатор для списка сделок: цветные точки и счётчик шагов.
export function FinancialChainProgress({
  steps,
}: {
  steps: FinancialChainStep[]
}) {
  if (steps.length === 0) return <span className="text-slate-400">—</span>
  const done = steps.filter((step) => step.status === 'done').length

  return (
    <span
      className="inline-flex items-center gap-2"
      title={steps.map(stepTitle).join('\n\n')}
    >
      <span className="flex items-center gap-1" aria-hidden="true">
        {steps.map((step) => (
          <span
            key={step.key}
            className={`h-2.5 w-2.5 rounded-full ${
              step.status === 'done' ? 'bg-green-500' : 'bg-slate-300'
            }`}
          />
        ))}
      </span>
      <span className="text-xs text-slate-600">
        {done} из {steps.length}
      </span>
    </span>
  )
}

// Полная цепочка для карточки сделки: шаги со статусами и стрелками.
export function FinancialChain({ steps }: { steps: FinancialChainStep[] }) {
  if (steps.length === 0) {
    return <p className="text-sm text-slate-500">Шаги цепочки не настроены.</p>
  }

  return (
    <div className="flex flex-wrap items-center gap-2">
      {steps.map((step, index) => {
        const done = step.status === 'done'
        return (
          <span key={step.key} className="flex items-center gap-2" title={stepTitle(step)}>
            <span
              className={`rounded-lg border px-3 py-2 text-center ${
                done
                  ? 'border-green-200 bg-green-50'
                  : 'border-dashed border-slate-300 bg-white'
              }`}
            >
              <span
                className={`block text-sm font-medium ${
                  done ? 'text-green-800' : 'text-slate-700'
                }`}
              >
                {step.label}
              </span>
              <span
                className={`block text-xs ${
                  done ? 'text-green-700' : 'text-slate-400'
                }`}
              >
                {done ? `Есть · ${step.count}` : 'Нет документа'}
              </span>
            </span>
            {index < steps.length - 1 && (
              <span className="text-slate-400" aria-hidden="true">
                →
              </span>
            )}
          </span>
        )
      })}
    </div>
  )
}
