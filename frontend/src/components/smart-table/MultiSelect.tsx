import { useCallback, useEffect, useRef, useState } from 'react'

// Закрытие выпадающего списка по клику вне него.
function useClickOutside(
  ref: React.RefObject<HTMLElement | null>,
  open: boolean,
  onClose: () => void,
) {
  useEffect(() => {
    if (!open) return
    const handler = (event: MouseEvent) => {
      if (ref.current && !ref.current.contains(event.target as Node)) onClose()
    }
    document.addEventListener('mousedown', handler)
    return () => document.removeEventListener('mousedown', handler)
  }, [open, onClose, ref])
}

// Мультивыбор с галочками: используется в фильтрах таблиц.
export function MultiSelect({
  label,
  hint,
  options,
  hidden,
  onChange,
}: {
  label: string
  hint: string
  options: [string, string][]
  hidden: Set<string>
  onChange: (next: Set<string>) => void
}) {
  const [open, setOpen] = useState(false)
  const rootRef = useRef<HTMLDivElement>(null)
  const close = useCallback(() => setOpen(false), [])
  useClickOutside(rootRef, open, close)

  const allVisible = hidden.size === 0
  const allHidden = options.length > 0 && options.every(([key]) => hidden.has(key))

  function toggle(key: string) {
    const next = new Set(hidden)
    if (next.has(key)) next.delete(key)
    else next.add(key)
    onChange(next)
  }

  return (
    <div className="st-filter-field st-filter-field--menu" ref={rootRef}>
      <span className="st-filter-label">{label}</span>
      <button
        type="button"
        className="st-button st-filter-menu-button"
        onClick={() => setOpen((value) => !value)}
      >
        {hidden.size > 0 ? `Скрыто: ${hidden.size}` : 'Все'} ▾
      </button>
      {open && (
        <div className="st-filter-dropdown">
          <p className="st-filter-hint">{hint}</p>
          <ul className="st-filter-list">
            {options.map(([key, text]) => (
              <li key={key}>
                <label className="st-filter-check">
                  <input
                    type="checkbox"
                    checked={!hidden.has(key)}
                    onChange={() => toggle(key)}
                  />
                  <span title={text}>{text}</span>
                </label>
              </li>
            ))}
          </ul>
          {options.length === 0 && <p className="st-filter-empty">Нет значений в данных</p>}
          {options.length > 0 && (
            <div className="st-filter-footer">
              <button
                type="button"
                className="st-button st-button--small"
                onClick={() => onChange(new Set())}
                disabled={allVisible}
              >
                Выбрать все
              </button>
              <button
                type="button"
                className="st-button st-button--small"
                onClick={() => onChange(new Set(options.map(([key]) => key)))}
                disabled={allHidden}
              >
                Снять все
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
