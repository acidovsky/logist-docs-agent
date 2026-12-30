import { useEffect, useRef, useState } from 'react'
import { getAutocompleteSuggestions } from '../api/autocomplete'

interface AutocompleteInputProps {
  fieldKey: string
  value: string
  onChange: (value: string) => void
  // Вызывается при уходе из поля (blur) — штатный коммит значения.
  onBlur?: () => void
  // Вызывается при выборе подсказки мышью/Enter (без blur инпута).
  onCommit?: (value: string) => void
  label?: string
  placeholder?: string
  disabled?: boolean
  className?: string
  dataDealField?: string
  id?: string
}

// Поле с подсказками при вводе: можно выбрать значение из списка или
// напечатать любое своё. Список запрашивается с бэкенда с задержкой,
// атрибут data-deal-field сохраняется для прокрутки к проблемному полю.
export default function AutocompleteInput({
  fieldKey,
  value,
  onChange,
  onBlur,
  onCommit,
  label,
  placeholder = '—',
  disabled = false,
  className = '',
  dataDealField,
  id,
}: AutocompleteInputProps) {
  const [open, setOpen] = useState(false)
  const [options, setOptions] = useState<string[]>([])
  const [highlighted, setHighlighted] = useState(-1)
  const inputRef = useRef<HTMLInputElement>(null)
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const requestRef = useRef(0)

  async function load(query: string): Promise<void> {
    const requestId = ++requestRef.current
    try {
      const result = await getAutocompleteSuggestions(fieldKey, query)
      // Не применяем устаревший ответ, если пользователь уже продолжил ввод.
      if (requestId !== requestRef.current) return
      setOptions(result)
    } catch {
      if (requestId === requestRef.current) setOptions([])
    }
  }

  function scheduleLoad(query: string): void {
    if (timerRef.current) clearTimeout(timerRef.current)
    timerRef.current = setTimeout(() => {
      void load(query)
    }, 250)
  }

  useEffect(() => {
    setOptions([])
    setOpen(false)
    setHighlighted(-1)
    return () => {
      if (timerRef.current) clearTimeout(timerRef.current)
    }
  }, [fieldKey])

  function select(option: string): void {
    onChange(option)
    onCommit?.(option)
    setOpen(false)
    setHighlighted(-1)
    inputRef.current?.focus()
  }

  return (
    <div className="relative w-full">
      <input
        ref={inputRef}
        id={id}
        type="text"
        role="combobox"
        aria-label={label}
        aria-expanded={open}
        aria-autocomplete="list"
        aria-controls={dataDealField ? `${dataDealField}-listbox` : undefined}
        autoComplete="off"
        data-deal-field={dataDealField}
        disabled={disabled}
        value={value}
        placeholder={placeholder}
        onFocus={() => {
          if (disabled) return
          setOpen(true)
          void load(value)
        }}
        onChange={(event) => {
          const next = event.target.value
          onChange(next)
          setOpen(true)
          setHighlighted(-1)
          scheduleLoad(next)
        }}
        onBlur={() => {
          if (timerRef.current) clearTimeout(timerRef.current)
          setOpen(false)
          setHighlighted(-1)
          onBlur?.()
        }}
        onKeyDown={(event) => {
          if (event.key === 'ArrowDown') {
            event.preventDefault()
            if (!open) {
              setOpen(true)
              void load(value)
            } else if (options.length > 0) {
              setHighlighted((index) => (index + 1) % options.length)
            }
          } else if (event.key === 'ArrowUp') {
            event.preventDefault()
            if (options.length > 0) {
              setHighlighted(
                (index) => (index - 1 + options.length) % options.length,
              )
            }
          } else if (event.key === 'Escape') {
            setOpen(false)
            setHighlighted(-1)
          } else if (event.key === 'Enter') {
            if (open && highlighted >= 0 && options[highlighted] != null) {
              event.preventDefault()
              select(options[highlighted])
            } else {
              // Штатный коммит введённого значения по blur.
              event.currentTarget.blur()
            }
          }
        }}
        className={className}
      />
      {open && !disabled && options.length > 0 && (
        <ul
          id={dataDealField ? `${dataDealField}-listbox` : undefined}
          role="listbox"
          className="absolute left-0 top-full z-30 mt-1 max-h-64 w-full overflow-y-auto rounded-lg border border-slate-300 bg-white py-1 shadow-lg"
        >
          {options.map((option, index) => (
            <li key={option}>
              <button
                type="button"
                role="option"
                aria-selected={index === highlighted}
                // onMouseDown + preventDefault: выбор срабатывает до blur инпута,
                // иначе commitField уйдёт со старым черновиком.
                onMouseDown={(event) => {
                  event.preventDefault()
                  select(option)
                }}
                onMouseEnter={() => setHighlighted(index)}
                className={`block w-full truncate px-3 py-1.5 text-left text-sm hover:bg-blue-50 ${
                  index === highlighted
                    ? 'bg-blue-50 font-medium text-blue-800'
                    : 'text-slate-800'
                }`}
              >
                {option}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
