// Пометки прямо в дереве документа: красное — ошибка,
// жёлтое — предупреждение или незаполненное поле.
export type JsonMarkKind = 'error' | 'warning' | 'empty'

export interface JsonMark {
  kind: JsonMarkKind
  message: string
}

interface JsonTreeProps {
  value: unknown
  marks?: Record<string, JsonMark>
  path?: string
  depth?: number
  rootLabel?: string
}

function childPath(base: string, key: string): string {
  if (!base) return key
  return /^\d+$/.test(key) ? `${base}[${key}]` : `${base}.${key}`
}

function isEmpty(value: unknown): boolean {
  if (value === null || value === undefined || value === '') return true
  if (Array.isArray(value)) return value.length === 0
  if (typeof value === 'object') return Object.keys(value as object).length === 0
  return false
}

function renderValue(value: unknown): string {
  if (typeof value === 'string') return JSON.stringify(value)
  if (value === undefined) return '—'
  if (typeof value === 'object') return value === null ? 'null' : ''
  return String(value)
}

function MarkBadge({ mark }: { mark: JsonMark }) {
  const danger = mark.kind === 'error'
  return (
    <span
      title={mark.message}
      className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold leading-none ${
        danger
          ? 'border-red-300 bg-red-100 text-red-800'
          : 'border-amber-300 bg-amber-100 text-amber-800'
      }`}
    >
      {danger ? '⛔' : '⚠'} {mark.message}
    </span>
  )
}

// Дерево подготовленного документа: вложенные объекты раскрываются
// по клику, пустые значения и ошибки подсвечиваются на месте.
export default function JsonTree({
  value,
  marks = {},
  path = '',
  depth = 0,
  rootLabel = 'Документ',
}: JsonTreeProps) {
  const mark = marks[path]
  const indent = depth > 0 ? 'pl-3' : ''

  if (value !== null && typeof value === 'object') {
    const entries: ReadonlyArray<readonly [string, unknown]> = Array.isArray(value)
      ? value.map((item, index) => [String(index), item] as const)
      : Object.entries(value as Record<string, unknown>)
    const isArray = Array.isArray(value)
    const name = path === '' ? rootLabel : path.split('.').pop() || path
    return (
      <div className={indent}>
        <details
          open={depth < 2}
          className="rounded border border-slate-200 bg-white"
        >
          <summary className="flex cursor-pointer flex-wrap items-center gap-2 px-2 py-1 font-mono text-xs text-slate-700 hover:bg-slate-50">
            <span className="text-slate-400">{isArray ? '[' : '{'}</span>
            <span className="font-semibold text-indigo-700">{name}</span>
            <span className="text-slate-400">
              {entries.length} {isArray ? 'эл.' : 'пол.'}
            </span>
            {mark && <MarkBadge mark={mark} />}
          </summary>
          <div className="space-y-0.5 border-l-2 border-slate-100 py-1 pl-2">
            {entries.map(([key, item]) => (
              <JsonTree
                key={key}
                value={item}
                marks={marks}
                path={childPath(path, key)}
                depth={depth + 1}
              />
            ))}
          </div>
          <div className="px-2 pb-1 font-mono text-xs text-slate-400">
            {isArray ? ']' : '}'}
          </div>
        </details>
      </div>
    )
  }

  const empty = isEmpty(value)
  const name = path.split('.').pop() || path
  const inlineMark =
    mark ?? (empty ? { kind: 'empty' as const, message: 'Не заполнено' } : null)

  return (
    <div
      className={`flex flex-wrap items-baseline gap-x-2 gap-y-1 py-0.5 font-mono text-xs ${indent}`}
    >
      <span className="font-semibold text-indigo-700">{name}</span>
      <span className="text-slate-400">:</span>
      <span className={empty ? 'text-amber-700' : 'text-emerald-700'}>
        {empty && typeof value === 'string' ? '«пусто»' : renderValue(value)}
      </span>
      {inlineMark && <MarkBadge mark={inlineMark} />}
    </div>
  )
}
