import { Fragment, useEffect, useRef, useState } from 'react'
import { useDropzone } from 'react-dropzone'
import { useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { getErrorMessage } from '../api/client'
import {
  addFieldRow,
  deleteFieldRow,
  getDealFields,
  getSabyCounterparties,
  importSabyCounterparties,
  updateDealField,
  uploadDocuments,
  type FieldValueInput,
} from '../api/deals'
import {
  COUNTERPARTY_ROLES,
  formatConfidence,
  type DocumentItem,
  type FieldRow,
  type FieldValue,
  type SabyCounterparty,
} from '../api/types'
import { FilesDrawerTab } from './FilesDrawer'
import AutocompleteInput from './AutocompleteInput'
import { AUTOCOMPLETE_FIELD_KEYS } from '../api/autocomplete'
import { getValidationSettings } from '../api/validation'
import {
  getEtrnReconciliation,
  getRoutePoints,
  getTransportDocuments,
  type EtrnFieldCheck,
  type EtrnReconciliation,
} from '../api/transport'
import {
  fromDateInputValue,
  isDatePickerField,
  toDateInputValue,
} from '../api/dates'

const OTHER_TAB_KEY = 'other'

// Разделы только для чтения: требования берутся из заявки (Saby),
// вручную не правятся и не дополняются записями.
const READONLY_TAB_KEYS = new Set(['vehicle_requirements'])

// Ключ черновика значения в локальном состоянии компонента.
function draftKey(rowId: string, fieldKey: string): string {
  return `${rowId}::${fieldKey}`
}

// В записи есть данные, если заполнено хотя бы одно поле, кроме системного ID.
function rowHasValues(row: FieldRow): boolean {
  return row.values.some(
    (field) =>
      field.source !== 'system' && (field.value ?? '').trim().length > 0,
  )
}

// Ключевые группы полей по разделам (зеркало REQUIRED_FIELD_GROUPS бэкенда):
// пустая группа в частично заполненной записи подсвечивается как «не заполнено».
const REQUIRED_GROUPS: Record<string, string[][]> = {
  transportations: [['номер_трн'], ['дата_трн'], ['направление']],
  counterparties: [
    ['контрагент_роль'],
    ['контрагент_название', 'контрагент_фио'],
    ['контрагент_инн'],
  ],
  drivers: [['Водитель_фио'], ['Водитель_инн'], ['ву_серия_номер']],
  vehicles: [['вин'], ['госномер'], ['марка']],
  cargo: [['наименование'], ['масса_брутто', 'масса_нетто'], ['количество_мест']],
  route: [
    ['точка_загрузки'],
    ['точка_выгрузки'],
    ['дата_погрузки'],
    ['дата_выгрузки'],
  ],
  cost: [
    ['стоимость_тип_операции'],
    ['стоимость_сумма_без_ндс', 'стоимость_сумма_с_ндс'],
    ['стоимость_валюта'],
  ],
  events: [['дата_время'], ['тип_события'], ['действие']],
}

// Проверка назначенного транспорта против требования заявки — зеркало
// серверной проверки в services/transport.py (vehicle_requirement_warnings).
const BODY_TYPE_SYNONYMS: ReadonlyArray<readonly [string, string]> = [
  ['седельн', 'седельный тягач'],
  ['тент', 'тентованный'],
  ['рефрижер', 'рефрижератор'],
  ['изотерм', 'изотермический'],
  ['цистерн', 'цистерна'],
  ['самосвал', 'самосвал'],
  ['контейнер', 'контейнеровоз'],
  ['платформ', 'платформа'],
  ['борт', 'бортовой'],
  ['фургон', 'фургон'],
]

function normalizeBodyType(value: string): string {
  const text = value
    .toLowerCase()
    .replace(/ё/g, 'е')
    .replace(/[^0-9a-zа-я]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
  if (!text) return ''
  for (const [needle, canonical] of BODY_TYPE_SYNONYMS) {
    if (text.includes(needle)) return canonical
  }
  return text
}

function parseCapacityKg(value: string): number | null {
  const text = value.toLowerCase().replace(/\u00a0/g, ' ')
  const match = /\d{1,3}(?: \d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?/.exec(text)
  if (!match) return null
  const number = Number(match[0].replace(/ /g, '').replace(',', '.'))
  if (text.includes('кг')) return number
  if (/тонн|(?<![а-яa-z])т(?![а-яa-z])/.test(text)) return number * 1000
  return number < 200 ? number * 1000 : number
}

// Пометка требования у поля назначенного транспорта всегда видна, если
// в заявке есть требование: пустое поле — синяя, несоответствие — жёлтая,
// совпадение — зелёная.
type RequirementCaptionState = {
  state: 'empty' | 'mismatch' | 'match'
  requiredValue: string
}

function requirementCaptionState(
  fieldKey: string,
  value: string,
  requirement: Record<string, string>,
): RequirementCaptionState | null {
  let required = ''
  if (fieldKey === 'тип_тс') {
    required = requirement['тип_тс'] || requirement['тип'] || ''
  } else if (fieldKey === 'тип') {
    required = requirement['тип'] || requirement['тип_тс'] || ''
  } else {
    required = requirement[fieldKey] || ''
  }
  required = required.trim()
  if (!required) return null
  const current = (value ?? '').trim()
  if (!current) return { state: 'empty', requiredValue: required }
  if (fieldKey === 'тип_тс' || fieldKey === 'тип') {
    return {
      state:
        normalizeBodyType(current) === normalizeBodyType(required)
          ? 'match'
          : 'mismatch',
      requiredValue: required,
    }
  }
  if (fieldKey === 'грузоподъемность') {
    const requiredKg = parseCapacityKg(required)
    const currentKg = parseCapacityKg(current)
    if (requiredKg !== null && currentKg !== null) {
      return {
        state: currentKg >= requiredKg ? 'match' : 'mismatch',
        requiredValue: required,
      }
    }
    return {
      state: current === required ? 'match' : 'mismatch',
      requiredValue: required,
    }
  }
  if (fieldKey === 'объем_кузова') {
    const requiredNum = Number(
      (/\d+(?:[.,]\d+)?/.exec(required)?.[0] ?? '').replace(',', '.'),
    )
    const currentNum = Number(
      (/\d+(?:[.,]\d+)?/.exec(current)?.[0] ?? '').replace(',', '.'),
    )
    if (requiredNum && currentNum) {
      return {
        state: currentNum >= requiredNum ? 'match' : 'mismatch',
        requiredValue: required,
      }
    }
    return {
      state: current === required ? 'match' : 'mismatch',
      requiredValue: required,
    }
  }
  return {
    state: current === required ? 'match' : 'mismatch',
    requiredValue: required,
  }
}

type FieldProblem = {
  kind: 'empty' | 'format'
  // Короткий заголовок ошибки («Проверьте дату»).
  message: string
  // Подробно: что именно не так в текущем значении и каким оно должно быть.
  detail: string
}

// Похожа ли дата на настоящую (ДД.ММ.ГГГГ или ГГГГ-ММ-ДД). Для событий
// допустимо время после даты: «01.12.2026 10:00», «2026-12-01T10:00:00».
export function isValidDateValue(value: string): boolean {
  const match =
    /^(\d{2})\.(\d{2})\.(\d{4})(?:[ T](\d{2}):(\d{2})(?::(\d{2}))?)?$/.exec(
      value,
    ) ?? /^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2})(?::(\d{2}))?)?$/.exec(
      value,
    )
  if (!match) return false
  const iso = match[1].length === 4
  const year = iso ? Number(match[1]) : Number(match[3])
  const month = Number(match[2])
  const day = iso ? Number(match[3]) : Number(match[1])
  const hour = match[4] ? Number(match[4]) : 0
  const minute = match[5] ? Number(match[5]) : 0
  const second = match[6] ? Number(match[6]) : 0
  const date = new Date(year, month - 1, day, hour, minute, second)
  return (
    date.getFullYear() === year &&
    date.getMonth() === month - 1 &&
    date.getDate() === day &&
    date.getHours() === hour &&
    date.getMinutes() === minute &&
    date.getSeconds() === second
  )
}

function isDateFieldKey(fieldKey: string): boolean {
  const key = fieldKey.toLowerCase()
  return key.startsWith('дата_') || key === 'дата_создания'
}

// Автокоррекция даты при сохранении: разделители «,», «/», «\», «-» и пробелы
// приводятся к точкам, день/месяц дополняются до двух цифр, год из двух цифр
// становится «20..». Если после даты идёт время (5–6 числовых групп —
// события), оно сохраняется следом в виде «ЧЧ:ММ[:СС]». Возвращает
// исправленную дату вида ДД.ММ.ГГГГ или null, если собрать настоящую дату
// не получается.
export function autoCorrectDate(value: string): string | null {
  const groups = value.trim().split(/\D+/).filter(Boolean)
  if (groups.length !== 3 && groups.length !== 5 && groups.length !== 6) {
    return null
  }
  const dateGroups = groups.slice(0, 3)
  const timeGroups = groups.slice(3)
  let year: string
  let month: string
  let day: string
  if (dateGroups[0].length === 4) {
    ;[year, month, day] = dateGroups
  } else {
    ;[day, month, year] = dateGroups
    if (year.length === 2) year = `20${year}`
  }
  if (year.length !== 4 || month.length > 2 || day.length > 2) return null
  if (timeGroups.some((group) => group.length > 2)) return null
  const datePart = `${day.padStart(2, '0')}.${month.padStart(2, '0')}.${year}`
  if (timeGroups.length === 0) {
    return isValidDateValue(datePart) ? datePart : null
  }
  const [hour, minute, second] = timeGroups
  // Секунды всегда дописываем: канонический вид даты-времени в Saby —
  // «ДД.ММ.ГГГГ ЧЧ:ММ:СС» (такой формат Saby отдаёт и такой разбирает
  // наш приём из Saby), «ЧЧ:ММ» без секунд остаётся только вводом.
  const timePart =
    `${hour.padStart(2, '0')}:${minute.padStart(2, '0')}:` +
    (second ? second.padStart(2, '0') : '00')
  const full = `${datePart} ${timePart}`
  return isValidDateValue(full) ? full : null
}

// Подробно, что именно не так с датой: разделители, части, календарь,
// а для событий — ещё и время после даты.
function dateProblemDetail(value: string): string {
  const v = value.trim()
  const notes: string[] = []
  // Разделители и буквы смотрим только в части даты: время в конце
  // (и «T» в ISO) — не признак смешанных разделителей.
  const dateText = v
    .replace(/\d{1,2}:\d{2}(?::\d{2})?\s*$/, '')
    .replace(/[\sTt,]+$/, '')
  const separators = [
    ...new Set(dateText.replace(/[\d\s]/g, '').split('')),
  ].filter((char) => ['.', ',', '/', '\\', '-'].includes(char))
  const letters = dateText.replace(/[^\p{L}]/gu, '')
  if (letters) {
    notes.push(`в дате есть буквы («${letters}») — нужны только цифры и точки`)
  }
  if (separators.includes(',')) {
    notes.push('между частями даты стоит запятая «,», а нужна точка «.»')
  }
  if (separators.includes('/')) {
    notes.push('между частями даты стоит слэш «/», а нужна точка «.»')
  }
  if (separators.includes('\\')) {
    notes.push('между частями даты стоит обратный слэш «\\», а нужна точка «.»')
  }
  if (separators.length > 1) {
    notes.push(`разделители смешаны: ${separators.join(' ')}`)
  }
  const groups = v.split(/\D+/).filter(Boolean)
  const hasTime = groups.length === 5 || groups.length === 6
  if (groups.length !== 3 && !hasTime) {
    notes.push(
      `частей найдено ${groups.length}, а нужно 3 (день, месяц, год) или 5–6 с временем (день, месяц, год, часы, минуты)`,
    )
  } else {
    const dateGroups = groups.slice(0, 3)
    const iso = dateGroups[0].length === 4
    const [first, second, third] = dateGroups.map((group) => Number(group))
    const year = iso ? first : third
    const month = second
    const day = iso ? third : first
    if (!iso && (dateGroups[0].length !== 2 || dateGroups[1].length !== 2)) {
      notes.push('день и месяц записываются двумя цифрами, например 05.03.2024')
    }
    if (dateGroups[2].length !== 4 && !iso) {
      notes.push('год записывается четырьмя цифрами, например 2024')
    }
    if (month < 1 || month > 12) {
      notes.push(`месяц «${month}» — такого месяца нет (бывают только 1–12)`)
    } else if (day < 1 || day > new Date(year, month, 0).getDate()) {
      notes.push(
        `день «${day}» не существует в этом месяце (в нём ${new Date(year, month, 0).getDate()} дней)`,
      )
    }
    if (year < 1900 || year > 2100) {
      notes.push(`год «${year}» похож на опечатку (ожидается примерно 1900–2100)`)
    }
    if (hasTime) {
      const [hour, minute, second] = groups
        .slice(3)
        .map((group) => Number(group))
      if (hour > 23) {
        notes.push(`час «${hour}» — такого часа нет (бывают только 0–23)`)
      }
      if (minute > 59) {
        notes.push(`минуты «${minute}» — бывает только 0–59`)
      }
      if (second !== undefined && second > 59) {
        notes.push(`секунды «${second}» — бывает только 0–59`)
      }
    }
  }
  const summary =
    notes.length > 0
      ? notes.join('; ')
      : 'ожидается формат ДД.ММ.ГГГГ или ДД.ММ.ГГГГ ЧЧ:ММ'
  return `Сейчас: «${v}». Проблема: ${summary}. Дата должна выглядеть так: 12.03.2024, для событий — 12.03.2024 14:30 или 2024-03-12.`
}

// Проверка формата непустого значения; null — ошибок не видно.
// checkKey — ключ проверки в настройках правил ошибок (админка).
function formatProblem(
  fieldKey: string,
  value: string,
): { message: string; detail: string; checkKey: string } | null {
  const digits = value.replace(/\D/g, '')
  const nonDigits = [...new Set(value.replace(/\d/g, '').replace(/\s/g, '').split(''))].join('')
  const key = fieldKey.toLowerCase()
  if (key.includes('инн') && digits.length !== 10 && digits.length !== 12) {
    return {
      message: 'Проверьте ИНН',
      checkKey: 'format_inn',
      detail:
        `Сейчас: «${value}» — ${digits.length} цифр` +
        (nonDigits ? `, среди символов есть нецифровые: ${nonDigits}` : '') +
        '. Нужно ровно 10 цифр (юрлицо) или 12 цифр (ИП) — без букв и пробелов.',
    }
  }
  if (key.includes('телефон') && digits.length < 10) {
    return {
      message: 'Проверьте телефон',
      checkKey: 'format_phone',
      detail: `Сейчас: «${value}» — ${digits.length} цифр. Нужно минимум 10 цифр, с кодом страны — 11 (например, +7 916 123-45-67).`,
    }
  }
  if (key.includes('бик') && digits.length !== 9) {
    return {
      message: 'Проверьте БИК',
      checkKey: 'format_bik',
      detail: `Сейчас: «${value}» — ${digits.length} цифр. У БИК всегда ровно 9 цифр.`,
    }
  }
  if (key.includes('расчетный') && digits.length !== 20) {
    return {
      message: 'Проверьте расчётный счёт',
      checkKey: 'format_account',
      detail: `Сейчас: «${value}» — ${digits.length} цифр. У расчётного счёта всегда ровно 20 цифр.`,
    }
  }
  if (
    fieldKey === 'госномер' &&
    !/^[А-ЯA-Z]\d{3}[А-ЯA-Z]{2}\d{2,3}(?:[А-ЯA-Z]{2,3})?$/i.test(
      value.replace(/\s/g, ''),
    )
  ) {
    return {
      message: 'Проверьте госномер',
      checkKey: 'format_plate',
      detail: `Сейчас: «${value}». Ожидается формат как «А123ВС77»: одна буква, три цифры, две буквы и регион. Допустимы только буквы А, В, Е, К, М, Н, О, Р, С, Т, У, Х.`,
    }
  }
  if (isDateFieldKey(fieldKey) && !isValidDateValue(value.trim())) {
    return {
      message: key.includes('время') ? 'Проверьте дату и время' : 'Проверьте дату',
      detail: dateProblemDetail(value),
      checkKey: 'format_date',
    }
  }
  return null
}

// Проблема поля: ошибка формата или пустое ключевое поле в заполненной записи.
// isEnabled — пропускает ли проверку настройка правил ошибок для текущего статуса.
function fieldProblem(
  tabKey: string,
  fieldKey: string,
  value: string,
  rowValues: Record<string, string>,
  rowHasAny: boolean,
  isEnabled?: (checkKey: string) => boolean,
): FieldProblem | null {
  const trimmed = (value ?? '').trim()
  if (trimmed) {
    const format = formatProblem(fieldKey, trimmed)
    if (!format) return null
    if (isEnabled && !isEnabled(format.checkKey)) return null
    return { kind: 'format', message: format.message, detail: format.detail }
  }
  if (!rowHasAny) return null
  if (isEnabled && !isEnabled(`empty_${tabKey}`)) return null
  const groups = REQUIRED_GROUPS[tabKey] ?? []
  const group = groups.find((candidate) => candidate.includes(fieldKey))
  if (!group) return null
  if (group.some((key) => (rowValues[key] ?? '').trim().length > 0)) return null
  return {
    kind: 'empty',
    message: 'Обязательное поле',
    detail: 'Обязательное поле',
  }
}

// Подзаголовок для документов водителя: паспорт и водительское удостоверение.
function driverGroup(tabKey: string, fieldKey: string): string | null {
  if (tabKey !== 'drivers') return null
  if (fieldKey === 'паспорт_серия_номер') return 'Паспорт'
  if (
    fieldKey === 'ву_серия_номер' ||
    fieldKey === 'дата_выдачи_ву'
  ) {
    return 'Водительское удостоверение'
  }
  return null
}

// Подпись источника значения рядом с названием поля.
function SourceBadge({ field }: { field: FieldValue }) {
  if (field.source === 'ocr') {
    return (
      <span className="rounded bg-green-50 px-1.5 py-0.5 text-[10px] font-normal text-green-700">
        OCR {formatConfidence(field.confidence)}
      </span>
    )
  }
  if (field.source === 'manual') {
    return (
      <span className="rounded bg-blue-50 px-1.5 py-0.5 text-[10px] font-normal text-blue-700">
        Вручную
      </span>
    )
  }
  if (field.source === 'saby') {
    return (
      <span className="rounded bg-indigo-50 px-1.5 py-0.5 text-[10px] font-normal text-indigo-700">
        Saby
      </span>
    )
  }
  return null
}

interface DealFieldsPanelProps {
  dealId: number
  // Текущий статус заказа: правила ошибок могут отличаться по статусам.
  statusId?: number | null
  readOnly?: boolean
  documents?: DocumentItem[]
  onRefresh?: () => void
  // Открыть боковую панель с файлами именно текущего раздела
  // (ключ раздела передаётся, чтобы панель показала только его файлы).
  onOpenFilesDrawer?: (tabKey: string) => void
}

// Панель полей сделки с вкладками по листам исходной таблицы ODS.
// Загрузка документов выполняется внутри выбранного раздела.
export default function DealFieldsPanel({
  dealId,
  statusId = null,
  readOnly = false,
  documents = [],
  onRefresh,
  onOpenFilesDrawer,
}: DealFieldsPanelProps) {
  const queryClient = useQueryClient()
  // Правила ошибок (админка): какие проверки включены для текущего статуса.
  const validationQuery = useQuery({
    queryKey: ['validation-settings'],
    queryFn: getValidationSettings,
    staleTime: 5 * 60 * 1000,
  })
  function checkEnabled(checkKey: string): boolean {
    const settings = validationQuery.data
    if (!settings) return true
    if (statusId != null) {
      const override = settings.by_status?.[String(statusId)]?.[checkKey]
      if (override !== undefined) return override
    }
    return settings.checks?.[checkKey] ?? true
  }
  const fieldsQuery = useQuery({
    queryKey: ['deal-fields', dealId],
    queryFn: () => getDealFields(dealId),
  })
  // Точки маршрута и транспортные документы — для подсказки у поля
  // «Точка выгрузки» в маршруте (все выгрузки и их ЭТрН одним списком).
  const routePointsQuery = useQuery({
    queryKey: ['route-points', dealId],
    queryFn: () => getRoutePoints(dealId),
  })
  const transportDocsQuery = useQuery({
    queryKey: ['transport-documents', dealId],
    queryFn: () => getTransportDocuments(dealId),
  })
  const reconciliationQuery = useQuery({
    queryKey: ['etrn-reconciliation', dealId],
    queryFn: () => getEtrnReconciliation(dealId),
    // Пока черновики Saby перезаписываются после правки поля, сервер
    // отдаёт pending — опрашиваем сверку, чтобы после сохранения сразу
    // показать «совпадает» (или реальное расхождение).
    refetchInterval: (query) =>
      query.state.data?.pending ? 1500 : false,
  })
  const reconciliationPending = Boolean(reconciliationQuery.data?.pending)
  // Ключ по идентификатору строки: сверка проверяет каждую запись вкладки,
  // а не только первую. Плоский ключ оставляем для совместимости со старым
  // форматом ответа.
  const reconByKey = new Map<string, EtrnFieldCheck>(
    (reconciliationPending ? [] : (reconciliationQuery.data?.fields ?? [])).flatMap(
      (item) => {
        const keys = [`${item.tab}:${item.field_key}`]
        if (item.row_id) keys.push(`${item.tab}:${item.row_id}:${item.field_key}`)
        if (item.row_index !== undefined) {
          keys.push(`${item.tab}#${item.row_index}:${item.field_key}`)
        }
        return keys.map((key) => [key, item] as const)
      },
    ),
  )
  const discrepancyEntries = reconciliationPending
    ? []
    : (reconciliationQuery.data?.fields ?? []).filter(
        (item) => item.status !== 'match',
      )
  // Вкладка хранится в адресе, чтобы из списка сделок можно было открыть нужный раздел.
  const [searchParams, setSearchParams] = useSearchParams()
  const requestedTab = searchParams.get('tab')
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const [dragOverTab, setDragOverTab] = useState<string | null>(null)
  const [problemCursor, setProblemCursor] = useState<number | null>(null)
  const [problemsOpen, setProblemsOpen] = useState(false)
  const [discrepanciesOpen, setDiscrepanciesOpen] = useState(false)
  const problemsRef = useRef<HTMLDivElement>(null)
  // Ярлычок ошибок: левый край прижат к левому краю экрана, ширина —
  // доля свободного поля слева (не шире 128px), на контент не залезает.
  const [problemsTabWidth, setProblemsTabWidth] = useState(64)
  const [error, setError] = useState('')

  // Ярлычок ошибок целиком в свободном поле слева от карточки и не залезает
  // на контент: левый край прижат к краю экрана, ширина — остаток поля
  // после отступа 12px до контента, но не шире 128px.
  // Пересчёт при загрузке полей и ресайзе окна.
  useEffect(() => {
    function measure(): void {
      const el = document.querySelector('[data-fields-panel]')
      if (el) {
        const gutter = Math.round(
          (el as HTMLElement).getBoundingClientRect().left,
        )
        if (gutter > 0) {
          const width = Math.min(128, Math.max(64, gutter - 12))
          setProblemsTabWidth(width)
          // Та же ширина — у ярлычка синхронизации в панели транспортных
          // документов: оба ярлычка слева ведут себя одинаково и на узком
          // экране (раньше у синхронизации была фиксированная ширина).
          document.documentElement.style.setProperty(
            '--qa-tab-width',
            `${width}px`,
          )
        }
      }
    }
    measure()
    const timer = window.setTimeout(measure, 80)
    window.addEventListener('resize', measure)
    return () => {
      window.removeEventListener('resize', measure)
      window.clearTimeout(timer)
      document.documentElement.style.removeProperty('--qa-tab-width')
    }
  }, [fieldsQuery.data])

  // Переход из списка заказов по бейджу проблем (?problems=1) сразу
  // раскрывает летающий список ошибок.
  useEffect(() => {
    if (searchParams.get('problems') === '1') {
      setProblemsOpen(true)
    }
  }, [searchParams])

  // Позиция низа этого виджета — для стекинга ярлычков слева: ярлычок
  // синхронизации (в панели транспортных документов) встаёт ниже нас,
  // когда мы раскрыты, и не перекрывается нашей панелью.
  useEffect(() => {
    const el = problemsRef.current
    if (!el) return
    function update(): void {
      const bottom = el?.getBoundingClientRect().bottom ?? 0
      if (bottom > 0) {
        document.documentElement.style.setProperty(
          '--qa-stack-bottom',
          `${Math.round(bottom)}px`,
        )
      }
    }
    update()
    const observer = new ResizeObserver(update)
    observer.observe(el)
    window.addEventListener('resize', update)
    return () => {
      observer.disconnect()
      window.removeEventListener('resize', update)
      document.documentElement.style.removeProperty('--qa-stack-bottom')
    }
  }, [problemsOpen, discrepanciesOpen, fieldsQuery.data, reconciliationQuery.data])

  // Раскрытый блок ошибок сворачивается обратно в значок при клике
  // в любое другое место экрана (или по Esc).
  useEffect(() => {
    if (!problemsOpen) return
    function onPointerDown(event: MouseEvent): void {
      if (
        problemsRef.current &&
        !problemsRef.current.contains(event.target as Node)
      ) {
        setProblemsOpen(false)
      }
    }
    function onKeyDown(event: KeyboardEvent): void {
      if (event.key === 'Escape') setProblemsOpen(false)
    }
    document.addEventListener('mousedown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('mousedown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [problemsOpen])

  useEffect(() => {
    if (!discrepanciesOpen) return
    function onPointerDown(event: MouseEvent): void {
      if (
        problemsRef.current &&
        !problemsRef.current.contains(event.target as Node)
      ) {
        setDiscrepanciesOpen(false)
      }
    }
    function onKeyDown(event: KeyboardEvent): void {
      if (event.key === 'Escape') setDiscrepanciesOpen(false)
    }
    document.addEventListener('mousedown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('mousedown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [discrepanciesOpen])

  // При получении данных сервера обновляем черновики введённых значений.
  useEffect(() => {
    if (!fieldsQuery.data) return
    const next: Record<string, string> = {}
    fieldsQuery.data.tabs.forEach((tab) => {
      tab.rows.forEach((row) => {
        row.values.forEach((field) => {
          next[draftKey(row.id, field.key)] = field.value ?? ''
        })
      })
    })
    setDrafts(next)
  }, [fieldsQuery.data])

  function applyFields(data: Awaited<ReturnType<typeof getDealFields>>): void {
    queryClient.setQueryData(['deal-fields', dealId], data)
    setError('')
    // Поля изменились — сразу перечитываем проверки/ошибки ЭТрН,
    // чтобы старые вопросы не висели после заполнения поля, и документы
    // (у черновиков Saby появляется бейдж «Не сохранено в Saby»).
    queryClient.invalidateQueries({ queryKey: ['sync-errors', dealId] })
    queryClient.invalidateQueries({ queryKey: ['transport-documents', dealId] })
    // До ответа сервера скрываем старые отметки «не совпадает»: пока идёт
    // перезапись черновиков Saby, сверка вернётся с pending=True.
    queryClient.setQueryData<EtrnReconciliation>(
      ['etrn-reconciliation', dealId],
      (previous) => (previous ? { ...previous, pending: true } : previous),
    )
    queryClient.invalidateQueries({ queryKey: ['etrn-reconciliation', dealId] })
  }

  const patchMutation = useMutation({
    mutationFn: (input: FieldValueInput) => updateDealField(dealId, input),
    onSuccess: applyFields,
    onError: (mutationError: unknown) => setError(getErrorMessage(mutationError)),
  })
  const addRowMutation = useMutation({
    mutationFn: (tab: string) => addFieldRow(dealId, tab),
    onSuccess: applyFields,
    onError: (mutationError: unknown) => setError(getErrorMessage(mutationError)),
  })
  const deleteRowMutation = useMutation({
    mutationFn: (input: { tab: string; rowId: string }) =>
      deleteFieldRow(dealId, input.tab, input.rowId),
    onSuccess: applyFields,
    onError: (mutationError: unknown) => setError(getErrorMessage(mutationError)),
  })
  const uploadMutation = useMutation({
    mutationFn: (input: { tab: string; files: File[] }) =>
      uploadDocuments(dealId, input.files, input.tab),
    onSuccess: () => {
      setError('')
      // Новые документы могут заполнить поля выбранного раздела.
      queryClient.invalidateQueries({ queryKey: ['deal-fields', dealId] })
      queryClient.invalidateQueries({ queryKey: ['sync-errors', dealId] })
      queryClient.invalidateQueries({ queryKey: ['transport-documents', dealId] })
      queryClient.invalidateQueries({ queryKey: ['etrn-reconciliation', dealId] })
      onRefresh?.()
    },
    onError: (mutationError: unknown) => setError(getErrorMessage(mutationError)),
  })

  // Выбор контрагентов из входящих документов Saby.
  const [sabyOpen, setSabyOpen] = useState(false)
  const [sabySearch, setSabySearch] = useState('')
  const [selectedInns, setSelectedInns] = useState<string[]>([])
  const sabyQuery = useQuery({
    queryKey: ['saby-counterparties'],
    queryFn: () => getSabyCounterparties(),
    enabled: sabyOpen,
    staleTime: 5 * 60 * 1000,
  })
  const sabyMutation = useMutation({
    mutationFn: (inns: string[]) => importSabyCounterparties(dealId, { inns }),
    onSuccess: (data) => {
      applyFields(data)
      setSabyOpen(false)
      setSelectedInns([])
      queryClient.invalidateQueries({ queryKey: ['deals'] })
    },
    onError: (mutationError: unknown) => setError(getErrorMessage(mutationError)),
  })

  const { getRootProps, getInputProps, isDragActive } = useDropzone({
    accept: {
      'image/jpeg': ['.jpg', '.jpeg'],
      'image/png': ['.png'],
      'application/pdf': ['.pdf'],
    },
    onDrop: (files: File[]) => {
      const tab = requestedTab ?? fieldsQuery.data?.tabs[0]?.key ?? OTHER_TAB_KEY
      if (
        files.length > 0 &&
        !readOnly &&
        !READONLY_TAB_KEYS.has(tab)
      ) {
        uploadMutation.mutate({ tab, files })
      }
    },
  })

  if (fieldsQuery.isLoading) {
    return (
      <div className="rounded-lg border border-slate-200 bg-white p-6">
        <p className="text-slate-600">Загрузка полей…</p>
      </div>
    )
  }

  if (fieldsQuery.isError) {
    return (
      <div className="rounded-lg border border-slate-200 bg-white p-6">
        <p className="text-red-600">{getErrorMessage(fieldsQuery.error)}</p>
      </div>
    )
  }

  const allTabs = fieldsQuery.data?.tabs ?? []
  // Требования к транспорту отдельной вкладкой не показываем: их значения
  // используются подсказками у полей вкладки «Транспорт» (см. requirementValues).
  const tabs = allTabs.filter((tab) => tab.key !== 'vehicle_requirements')
  const currentTab = tabs.find((tab) => tab.key === requestedTab) ?? tabs[0]
  if (!currentTab) return null
  // Текущий раздел может быть полностью только для чтения (требования из заявки).
  const tabReadOnly = readOnly || READONLY_TAB_KEYS.has(currentTab.key)
  // Значения требования заявки — для подсказок у полей транспорта.
  const requirementTab = allTabs.find(
    (tab) => tab.key === 'vehicle_requirements',
  )
  const requirementRow = requirementTab?.rows.find((row) =>
    rowHasValues(row),
  )
  const requirementValues: Record<string, string> = requirementRow
    ? Object.fromEntries(
        requirementRow.values.map((field) => [
          field.key,
          field.value ?? '',
        ]),
      )
    : {}

  // Переключение вкладки обновляет адрес, не добавляя запись в историю.
  function selectTab(key: string): void {
    const next = new URLSearchParams(searchParams)
    next.set('tab', key)
    setSearchParams(next, { replace: true })
  }

  const currentDocuments = documents.filter((document) =>
    currentTab.key === OTHER_TAB_KEY
      ? !document.tab_key
      : document.tab_key === currentTab.key,
  )
  const otherDocumentsCount = documents.filter(
    (document) => !document.tab_key,
  ).length

  // Все точки выгрузки для подсказки у поля «Точка выгрузки»:
  // сначала записи RoutePoint (каждая со своей ЭТрН), иначе — различные
  // адреса из строк вкладки «Маршрут».
  const unloadPointRows = (routePointsQuery.data ?? []).filter(
    (point) => point.kind === 'unload',
  )
  const routeFieldUnloadAddresses = [
    ...new Set(
      (fieldsQuery.data?.tabs.find((tab) => tab.key === 'route')?.rows ?? [])
        .map(
          (row) =>
            row.values.find((field) => field.key === 'точка_выгрузки')
              ?.value ?? '',
        )
        .map((value) => value.trim())
        .filter(Boolean),
    ),
  ]
  const unloadPoints: { key: string; address: string; routePointId: number | null }[] =
    unloadPointRows.length > 0
      ? unloadPointRows.map((point) => ({
          key: `point-${point.id}`,
          address: point.address,
          routePointId: point.id,
        }))
      : routeFieldUnloadAddresses.map((address, index) => ({
          key: `field-${index}`,
          address,
          routePointId: null,
        }))
  const etrnDocsForPoints = (transportDocsQuery.data ?? []).filter(
    (doc) => doc.doc_type === 'ETRN',
  )
  function etrnForUnloadPoint(point: (typeof unloadPoints)[number]) {
    return etrnDocsForPoints.find((doc) =>
      point.routePointId != null
        ? doc.route_point_id === point.routePointId
        : doc.route_point_id == null &&
          doc.payload?.unload_point === point.address,
    )
  }

  // Сводка замечаний по всем разделам: пустые ключевые поля и ошибки формата.
  const problemsByTab = (fieldsQuery.data?.tabs ?? [])
    .map((tab) => {
      let empty = 0
      let format = 0
      tab.rows.forEach((row) => {
        const values: Record<string, string> = {}
        row.values
          .filter((field) => field.source !== 'system')
          .forEach((field) => {
            values[field.key] =
              drafts[draftKey(row.id, field.key)] ?? field.value ?? ''
          })
        const hasAny = Object.values(values).some(
          (value) => (value ?? '').trim().length > 0,
        )
        Object.entries(values).forEach(([key, value]) => {
          const problem = fieldProblem(tab.key, key, value, values, hasAny, checkEnabled)
          if (problem?.kind === 'format') format += 1
          else if (problem) empty += 1
        })
      })
      return { key: tab.key, label: tab.label, empty, format }
    })
    .filter((tab) => tab.empty + tab.format > 0)
  const totalProblems = problemsByTab.reduce(
    (sum, tab) => sum + tab.empty + tab.format,
    0,
  )
  const totalFormatProblems = problemsByTab.reduce(
    (sum, tab) => sum + tab.format,
    0,
  )
  const totalEmptyProblems = totalProblems - totalFormatProblems
  const problemsSummary = [
    totalFormatProblems > 0 ? `ошибок ${totalFormatProblems}` : '',
    totalEmptyProblems > 0 ? `вопросов ${totalEmptyProblems}` : '',
  ]
    .filter(Boolean)
    .join(', ')
  // Строки-счётчики ярлычка: ошибки — стоп ⛔, вопросы (не заполнено) — «?».
  // Если есть и то и другое, показываются оба счётчика сразу.
  const problemCountRows = (
    <>
      {totalFormatProblems > 0 && (
        <span className="flex items-center gap-1.5 leading-none">
          <span aria-hidden="true" className="text-lg leading-none">
            ⛔
          </span>
          <span className="text-[22px] font-bold leading-none">
            {totalFormatProblems}
          </span>
        </span>
      )}
      {totalEmptyProblems > 0 && (
        <span className="flex items-center gap-1.5 leading-none">
          <span
            aria-hidden="true"
            className="flex h-5 w-5 items-center justify-center rounded-full bg-white/30 text-sm font-black leading-none"
          >
            ?
          </span>
          <span className="text-[22px] font-bold leading-none">
            {totalEmptyProblems}
          </span>
        </span>
      )}
    </>
  )

  // Все проблемные поля по порядку — для перелистывания «Далее/Назад»
  // и для летающего списка ошибок справа.
  const problemEntries = (fieldsQuery.data?.tabs ?? []).flatMap((tab) =>
    tab.rows.flatMap((row) => {
      const values: Record<string, string> = {}
      row.values
        .filter((field) => field.source !== 'system')
        .forEach((field) => {
          values[field.key] =
            drafts[draftKey(row.id, field.key)] ?? field.value ?? ''
        })
      const hasAny = Object.values(values).some(
        (value) => (value ?? '').trim().length > 0,
      )
      return row.values
        .filter((field) => field.source !== 'system')
        .flatMap((field) => {
          const value = values[field.key] ?? ''
          const problem = fieldProblem(tab.key, field.key, value, values, hasAny, checkEnabled)
          return problem
            ? [
                {
                  tabKey: tab.key,
                  tabLabel: tab.label,
                  rowId: row.id,
                  fieldKey: field.key,
                  fieldLabel: field.label,
                  value,
                  problem,
                },
              ]
            : []
        })
    }),
  )

  // Перейти к конкретному проблемному полю с фокусом на него.
  function goToProblemAt(index: number): void {
    const entry = problemEntries[index]
    if (!entry) return
    setProblemCursor(index)
    selectTab(entry.tabKey)
    window.setTimeout(() => {
      const el = document.querySelector(
        `[data-deal-field="${entry.tabKey}:${entry.rowId}:${entry.fieldKey}"]`,
      )
      el?.scrollIntoView({ block: 'center' })
      ;(el as HTMLElement | null)?.focus({ preventScroll: true })
    }, 60)
  }

  function goToReconField(entry: EtrnFieldCheck): void {
    selectTab(entry.tab)
    window.setTimeout(() => {
      const fields = Array.from(
        document.querySelectorAll<HTMLElement>('[data-deal-field]'),
      )
      const el = fields.find((item) => {
        const key = item.getAttribute('data-deal-field') || ''
        if (entry.row_id) {
          return key === `${entry.tab}:${entry.row_id}:${entry.field_key}`
        }
        return (
          key.startsWith(`${entry.tab}:`) &&
          key.endsWith(`:${entry.field_key}`)
        )
      })
      el?.scrollIntoView({ block: 'center' })
      el?.focus({ preventScroll: true })
    }, 60)
  }

  // Сохраняем поле по blur, если значение действительно изменилось.
  // Дату с запятой/слэшем вместо точки исправляем автоматически на месте.
  function commitField(
    rowId: string,
    field: FieldValue,
    explicitValue?: string,
  ): void {
    const inputId = draftKey(rowId, field.key)
    let nextValue = (explicitValue ?? drafts[inputId] ?? '').trim()
    if (isDateFieldKey(field.key)) {
      const corrected = autoCorrectDate(nextValue)
      if (corrected && corrected !== nextValue) {
        nextValue = corrected
        setDrafts((previous) => ({ ...previous, [inputId]: corrected }))
      }
    }
    const currentValue = (field.value ?? '').trim()
    if (nextValue === currentValue) return
    patchMutation.mutate({
      tab: currentTab.key,
      row_id: rowId,
      field_key: field.key,
      value: nextValue || null,
    })
  }

  function handleDeleteRow(rowId: string, index: number): void {
    if (!window.confirm(`Удалить запись ${index + 1} из вкладки «${currentTab.label}»?`)) {
      return
    }
    deleteRowMutation.mutate({ tab: currentTab.key, rowId })
  }

  return (
    <div
      data-fields-panel
      className="azw-widget rounded-lg border border-slate-200 bg-white p-6"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold">Поля заказа</h2>
        </div>
      </div>

      <div className="mt-4 flex gap-1.5" role="tablist">
        {tabs.map((tab) => {
          const selected = tab.key === currentTab.key
          const isOther = tab.key === OTHER_TAB_KEY
          const count = isOther
            ? otherDocumentsCount
            : tab.rows.filter(rowHasValues).length
          const filled = count > 0
          // Цвет вкладки рассказывает о заполненности: зелёный — есть данные,
          // серый — пусто, красный — документы без раздела. Выбранная вкладка
          // не перекрашивается в синий, а становится светлее и получает рамку
          // в своём же цвете.
          const idleColorClass = filled
            ? isOther
              ? 'border-red-200 bg-red-100 text-red-700 hover:bg-red-200'
              : 'border-green-200 bg-green-100 text-green-800 hover:bg-green-200'
            : 'border-slate-200 bg-slate-100 text-slate-600 hover:bg-slate-200'
          const selectedColorClass = filled
            ? isOther
              ? 'border-red-400 bg-red-50 text-red-800 ring-2 ring-red-300'
              : 'border-green-400 bg-green-50 text-green-900 ring-2 ring-green-300'
            : 'border-slate-400 bg-slate-50 text-slate-700 ring-2 ring-slate-300'
          return (
            <button
              key={tab.key}
              type="button"
              role="tab"
              aria-selected={selected}
              onClick={() => selectTab(tab.key)}
              onDragOver={(event) => {
                event.preventDefault()
                setDragOverTab(tab.key)
              }}
              onDragLeave={() => setDragOverTab(null)}
              onDrop={(event) => {
                event.preventDefault()
                setDragOverTab(null)
                const files = Array.from(event.dataTransfer.files)
                if (
                  files.length > 0 &&
                  !readOnly &&
                  !READONLY_TAB_KEYS.has(tab.key)
                ) {
                  uploadMutation.mutate({ tab: tab.key, files })
                  selectTab(tab.key)
                }
              }}
              title={
                isOther
                  ? `Документов без раздела: ${count}`
                  : `Записей в разделе «${tab.label}»: ${count}`
              }
              className={`flex min-h-11 min-w-0 flex-1 items-center gap-1.5 overflow-hidden rounded-lg border-2 border-dashed px-2 py-2 text-sm transition-colors ${
                selected
                  ? `font-semibold shadow-sm ${selectedColorClass}`
                  : `font-medium ${idleColorClass}`
              }${dragOverTab === tab.key ? ' ring-4 ring-blue-400 ring-inset' : ''}`}
            >
              {/* Название сокращается с троеточием, число записей всегда видно в конце. */}
              <span className="min-w-0 flex-1 truncate text-left">
                {tab.label}
              </span>
              <span className="shrink-0 font-semibold">({count})</span>
            </button>
          )
        })}
      </div>
      {/* Летающий блок ошибок слева: в свёрнутом виде — маленькая
          квадратная ручка у левого края экрана (ничего не перекрывает);
          по клику раскрывается, клик в другое место сворачивает обратно.
          В списке — просто кликабельный текст ошибки (подробности — в title),
          без полосок, шариков и прокруток. */}
      <div
        ref={problemsRef}
        className="fixed left-0 top-36 z-40 flex flex-col items-start gap-2"
      >
        {totalProblems > 0 && (
        <>
          {!problemsOpen && (
            <button
              type="button"
              onClick={() => setProblemsOpen(true)}
              aria-label={`Вопросы перед отправкой: ${problemsSummary}. Нажмите, чтобы открыть список ошибок`}
              title={`Вопросы перед отправкой (${problemsSummary}) — нажмите, чтобы открыть`}
              style={{ width: problemsTabWidth }}
              className={`flex min-h-14 flex-col items-center justify-center gap-1 overflow-hidden rounded-l-none rounded-r-xl border-2 border-l-0 px-2 py-1.5 text-white shadow-lg transition-[width] duration-200 ${
                problemsByTab.some((tab) => tab.format > 0)
                  ? 'border-red-700 bg-red-600 hover:bg-red-700'
                  : 'border-amber-600 bg-amber-500 hover:bg-amber-600'
              }`}
            >
              {problemCountRows}
            </button>
          )}
          {problemsOpen && (
          <div
            className={`flex max-w-[calc(100vw-1rem)] items-stretch overflow-hidden rounded-l-none rounded-r-2xl border-2 border-l-0 bg-white shadow-xl ${
              problemsByTab.some((tab) => tab.format > 0)
                ? 'border-red-600'
                : 'border-amber-500'
            }`}
          >
            {/* Ярлычок с цифрой остаётся слева; список ошибок раскрывается
                из него вправо единым блоком. */}
            <button
              type="button"
              onClick={() => setProblemsOpen(false)}
              aria-label="Свернуть список ошибок"
              title="Свернуть список ошибок"
              className={`flex w-16 shrink-0 flex-col items-center justify-center gap-1 text-white transition-colors ${
                problemsByTab.some((tab) => tab.format > 0)
                  ? 'bg-red-600 hover:bg-red-700'
                  : 'bg-amber-500 hover:bg-amber-600'
              }`}
            >
              {problemCountRows}
            </button>
            <div className="min-w-0 p-3">
              <div className="mb-1.5 flex items-center justify-between gap-3">
                <span
                  className={`text-sm font-semibold ${
                    problemsByTab.some((tab) => tab.format > 0)
                      ? 'text-red-800'
                      : 'text-amber-900'
                  }`}
                >
                  Вопросы перед отправкой
                </span>
                {totalFormatProblems > 0 && (
                  <span className="rounded-full bg-red-100 px-2 py-0.5 text-xs font-bold text-red-700">
                    ⛔ Ошибки: {totalFormatProblems}
                  </span>
                )}
                {totalEmptyProblems > 0 && (
                  <span className="rounded-full bg-amber-100 px-2 py-0.5 text-xs font-bold text-amber-800">
                    ? Вопросы: {totalEmptyProblems}
                  </span>
                )}
                <button
                  type="button"
                  onClick={() => setProblemsOpen(false)}
                  aria-label="Свернуть список ошибок"
                  className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full border border-slate-300 text-sm leading-none text-slate-600 hover:bg-slate-100"
                >
                  ×
                </button>
              </div>
              <ul className="space-y-1">
                {problemEntries.map((entry, index) => (
                  <li
                    key={`${entry.tabKey}:${entry.rowId}:${entry.fieldKey}`}
                    className={`flex items-center gap-2 rounded-lg px-2 py-1.5 ${
                      entry.problem.kind === 'format'
                        ? 'text-red-800'
                        : 'text-amber-800'
                    } ${problemCursor === index ? 'bg-slate-100' : ''}`}
                  >
                    {entry.problem.kind === 'format' ? (
                      <span
                        aria-hidden="true"
                        className="shrink-0 text-base leading-none"
                      >
                        ⛔
                      </span>
                    ) : (
                      <span
                        aria-hidden="true"
                        className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-amber-500 text-[11px] font-black text-white"
                      >
                        ?
                      </span>
                    )}
                    <button
                      type="button"
                      onClick={() => goToProblemAt(index)}
                      title={`${entry.problem.detail}${
                        entry.value.trim()
                          ? ` Значение сейчас: «${entry.value.trim()}»`
                          : ''
                      }`}
                      className="min-w-0 flex-1 text-left"
                    >
                      <span className="block break-words text-xs font-semibold">
                        {entry.tabLabel} · {entry.fieldLabel}
                      </span>
                      <span className="block break-words text-[11px] opacity-80">
                        {entry.problem.message}
                        {entry.value ? `: «${entry.value.trim()}»` : ''}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          </div>
          )}
        </>
        )}
        {discrepancyEntries.length > 0 && (
          <div>
            {!discrepanciesOpen && (
              <button
                type="button"
                onClick={() => setDiscrepanciesOpen(true)}
                aria-label={`Расхождения с ЭТрН: ${discrepancyEntries.length}. Нажмите, чтобы открыть список`}
                title={`Расхождения с ЭТрН (${discrepancyEntries.length}) — нажмите, чтобы открыть`}
                style={{ width: problemsTabWidth }}
                className="flex min-h-14 flex-col items-center justify-center gap-1 overflow-hidden rounded-l-none rounded-r-xl border-2 border-l-0 border-amber-600 bg-amber-500 px-2 py-1.5 text-white shadow-lg transition-[width] duration-200 hover:bg-amber-600"
              >
                <span className="flex items-center gap-1.5 leading-none">
                  <span
                    aria-hidden="true"
                    className="flex h-5 w-5 items-center justify-center rounded-full bg-white/30 text-sm font-black leading-none"
                  >
                    ≠
                  </span>
                  <span className="text-[22px] font-bold leading-none">
                    {discrepancyEntries.length}
                  </span>
                </span>
              </button>
            )}
            {discrepanciesOpen && (
              <div className="flex max-w-[calc(100vw-1rem)] items-stretch overflow-hidden rounded-l-none rounded-r-2xl border-2 border-l-0 border-amber-500 bg-white shadow-xl">
                <button
                  type="button"
                  onClick={() => setDiscrepanciesOpen(false)}
                  aria-label="Свернуть список расхождений"
                  title="Свернуть список расхождений"
                  className="flex w-16 shrink-0 flex-col items-center justify-center gap-1 bg-amber-500 text-white transition-colors hover:bg-amber-600"
                >
                  <span className="flex items-center gap-1.5 leading-none">
                    <span
                      aria-hidden="true"
                      className="flex h-5 w-5 items-center justify-center rounded-full bg-white/30 text-sm font-black leading-none"
                    >
                      ≠
                    </span>
                    <span className="text-[22px] font-bold leading-none">
                      {discrepancyEntries.length}
                    </span>
                  </span>
                </button>
                <div className="min-w-0 p-3">
                  <div className="mb-1.5 flex items-center justify-between gap-3">
                    <span className="text-sm font-semibold text-amber-900">
                      Расхождения с ЭТрН
                    </span>
                    <span className="rounded-full bg-amber-100 px-2 py-0.5 text-xs font-bold text-amber-800">
                      ≠ {discrepancyEntries.length}
                    </span>
                    <button
                      type="button"
                      onClick={() => setDiscrepanciesOpen(false)}
                      aria-label="Свернуть список расхождений"
                      className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full border border-slate-300 text-sm leading-none text-slate-600 hover:bg-slate-100"
                    >
                      ×
                    </button>
                  </div>
                  <ul className="max-h-[60vh] space-y-1 overflow-y-auto">
                    {discrepancyEntries.map((entry) => (
                      <li
                        key={`${entry.tab}:${entry.field_key}`}
                        className="flex items-center gap-2 rounded-lg px-2 py-1.5 text-amber-800"
                      >
                        <span
                          aria-hidden="true"
                          className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-amber-500 text-[11px] font-black text-white"
                        >
                          ≠
                        </span>
                        <button
                          type="button"
                          onClick={() => goToReconField(entry)}
                          title={entry.message}
                          className="min-w-0 flex-1 text-left"
                        >
                          <span className="block break-words text-xs font-semibold">
                            {fieldsQuery.data?.tabs.find(
                              (tab) => tab.key === entry.tab,
                            )?.label ?? entry.tab}{' '}
                            · {entry.field_label}
                          </span>
                          <span className="block break-words text-[11px] opacity-80">
                            {entry.message}
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
              </div>
            )}
          </div>
        )}
      </div>

      <div className="mt-4 space-y-4" role="tabpanel">
        {!tabReadOnly && (
          <div className="flex items-stretch">
            <div
              {...getRootProps()}
              className="min-w-0 flex-1 cursor-pointer rounded-l-lg rounded-r-none border-2 border-r-0 border-dashed border-slate-300 p-4 text-center text-slate-600 hover:border-slate-500"
            >
              <input {...getInputProps()} />
              <p className="text-sm font-medium">
                Загрузить документы в раздел «{currentTab.label}»
              </p>
              <p className="mt-1 text-xs">
                {isDragActive
                  ? 'Отпустите файлы здесь'
                  : 'JPG, PNG или PDF — перетащите сюда либо нажмите для выбора'}
              </p>
              {uploadMutation.isPending && (
                <p className="mt-2 text-sm text-blue-700">Распознаём документы…</p>
              )}
            </div>
            {/* Серая ручка во всю высоту зоны раздела: вместе с полем —
                один блок, на стыке углы острые. */}
            {onOpenFilesDrawer && (
              <FilesDrawerTab
                count={
                  currentTab.key === OTHER_TAB_KEY
                    ? documents.filter((doc) => !doc.tab_key).length
                    : documents.filter(
                        (doc) => doc.tab_key === currentTab.key,
                      ).length
                }
                onOpen={() => onOpenFilesDrawer(currentTab.key)}
              />
            )}
          </div>
        )}

        {currentTab.key === OTHER_TAB_KEY && currentDocuments.length === 0 && (
          <p className="text-sm text-slate-500">В «Другое» нет документов.</p>
        )}

        {currentTab.rows.map((row, rowIndex) => {
          const visibleFields = row.values.filter(
            (field) => field.source !== 'system',
          )
          const rowValues: Record<string, string> = {}
          visibleFields.forEach((field) => {
            rowValues[field.key] =
              drafts[draftKey(row.id, field.key)] ?? field.value ?? ''
          })
          const rowHasAnyValue = Object.values(rowValues).some(
            (value) => (value ?? '').trim().length > 0,
          )
          const rowProblems = visibleFields
            .map((field) =>
              fieldProblem(
                currentTab.key,
                field.key,
                rowValues[field.key] ?? '',
                rowValues,
                rowHasAnyValue,
                checkEnabled,
              ),
            )
            .filter((problem): problem is FieldProblem => problem !== null)
          const formatProblemsCount = rowProblems.filter(
            (problem) => problem.kind === 'format',
          ).length
          const emptyProblemsCount = rowProblems.length - formatProblemsCount
          const partyTitle =
            currentTab.key === 'counterparties'
              ? [
                  rowValues['контрагент_роль'],
                  rowValues['контрагент_название'] || rowValues['контрагент_фио'],
                ]
                  .map((value) => (value ?? '').trim())
                  .filter(Boolean)
                  .join(' · ')
              : ''
          const partyRole =
            currentTab.key === 'counterparties'
              ? (rowValues['контрагент_роль'] ?? '').trim()
              : ''
          const partyName =
            currentTab.key === 'counterparties'
              ? (
                  rowValues['контрагент_название'] ||
                  rowValues['контрагент_фио'] ||
                  ''
                ).trim()
              : ''
          const partyInn =
            currentTab.key === 'counterparties'
              ? (rowValues['контрагент_инн'] ?? '').trim()
              : ''
          return (
          <div
            key={row.id}
            className={
              currentTab.key === 'counterparties'
                ? 'rounded-xl border-2 border-slate-300 border-l-indigo-500 bg-white p-4 shadow-sm [border-left-width:8px]'
                : 'rounded-lg border border-slate-200 p-4'
            }
          >
            <div className="flex items-center justify-between gap-3">
              <div className="flex flex-wrap items-center gap-3">
                {currentTab.key === 'counterparties' && (
                  <span
                    aria-hidden="true"
                    className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-indigo-600 text-sm font-bold text-white"
                  >
                    {rowIndex + 1}
                  </span>
                )}
                <div>
                  {partyRole && (
                    <p className="text-xs font-semibold uppercase tracking-wide text-indigo-600">
                      {partyRole}
                    </p>
                  )}
                  <h3
                    className={
                      currentTab.key === 'counterparties'
                        ? 'text-lg font-semibold leading-tight text-slate-900'
                        : 'text-sm font-semibold text-slate-700'
                    }
                  >
                    {(currentTab.key === 'counterparties' && partyName) ||
                      partyTitle ||
                      `${currentTab.label}: запись ${rowIndex + 1}`}
                  </h3>
                  {partyInn && (
                    <p className="text-xs text-slate-500">ИНН {partyInn}</p>
                  )}
                </div>
                {formatProblemsCount > 0 && (
                  <span className="rounded-full bg-red-100 px-2 py-0.5 text-xs font-medium text-red-700">
                    ⛔ Есть ошибки: {formatProblemsCount}
                  </span>
                )}
                {emptyProblemsCount > 0 && (
                  <span className="rounded-full bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-800">
                    ? Обязательное поле: {emptyProblemsCount}
                  </span>
                )}
              </div>
              {!tabReadOnly && currentTab.rows.length > 1 && (
                <button
                  type="button"
                  aria-label={`Удалить запись ${rowIndex + 1} из вкладки «${currentTab.label}»`}
                  title="Удалить запись"
                  onClick={() => handleDeleteRow(row.id, rowIndex)}
                  disabled={deleteRowMutation.isPending}
                  className="flex h-14 w-14 shrink-0 flex-col items-center justify-center gap-0.5 self-center rounded-xl border-[3px] border-red-300 bg-red-50 text-red-600 transition-colors hover:bg-red-600 hover:text-white disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <span aria-hidden="true" className="text-2xl font-black leading-none">
                    −
                  </span>
                  <span className="text-[10px] font-semibold leading-none">
                    удалить
                  </span>
                </button>
              )}
            </div>

            <div className="mt-5 grid grid-cols-1 gap-x-5 gap-y-4 md:grid-cols-2">
              {visibleFields.map((field, index) => {
                const inputId = draftKey(row.id, field.key)
                const currentValue = drafts[inputId] ?? field.value ?? ''
                const problem = fieldProblem(
                  currentTab.key,
                  field.key,
                  currentValue,
                  rowValues,
                  rowHasAnyValue,
                  checkEnabled,
                )
                // Подсказка требования справа у поля транспорта (ярко, если
                // поле пустое; ⚠, если заполнено не по требованию; иначе нет).
                const reqCaption =
                  currentTab.key === 'vehicles'
                    ? requirementCaptionState(
                        field.key,
                        currentValue,
                        requirementValues,
                      )
                    : null
                const recon =
                  reconByKey.get(`${currentTab.key}:${row.id}:${field.key}`) ??
                  reconByKey.get(`${currentTab.key}#${rowIndex}:${field.key}`) ??
                  (rowIndex === 0
                    ? reconByKey.get(`${currentTab.key}:${field.key}`)
                    : undefined)
                const group = driverGroup(currentTab.key, field.key)
                const firstInGroup =
                  group !== null &&
                  visibleFields.findIndex(
                    (item) => driverGroup(currentTab.key, item.key) === group,
                  ) === index
                return (
                  <Fragment key={field.key}>
                    {firstInGroup && (
                      <h4 className="col-span-full border-b border-slate-200 pb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">
                        {group}
                      </h4>
                    )}
                    {/* Не <label>: клик по подписи, бейджам или пустому месту
                        после поля не должен фокусировать ввод и показывать
                        мигающий курсор вне самого поля. */}
                    <div className="block">
                      <span className="flex flex-wrap items-center gap-2 text-sm font-medium text-slate-700">
                        {field.label}
                        <SourceBadge field={field} />
                        {recon &&
                          (recon.status === 'match' ? (
                            <span
                              role="img"
                              aria-label={`${field.label}: совпадает с ЭТрН`}
                              title="Совпадает с ЭТрН"
                              className="shrink-0 text-sm font-bold leading-none text-emerald-600"
                            >
                              ✓
                            </span>
                          ) : (
                            <span
                              role="img"
                              aria-label={`${field.label}: ${recon.message}`}
                              title={recon.message}
                              className="flex h-5 w-5 shrink-0 cursor-help items-center justify-center rounded-full bg-amber-500 text-xs font-black leading-none text-white"
                            >
                              ≠
                            </span>
                          ))}
                        {problem && (
                          <span className="group relative ml-auto shrink-0">
                            <span
                              role="img"
                              aria-label={`${field.label}: ${problem.detail}`}
                              className={`flex h-6 w-6 cursor-help items-center justify-center leading-none ${
                                problem.kind === 'format'
                                  ? 'text-xl'
                                  : 'rounded-full bg-amber-500 text-xs font-black text-white'
                              }`}
                            >
                              {problem.kind === 'format' ? '⛔' : '?'}
                            </span>
                            <span className="pointer-events-none absolute right-0 top-full z-30 mt-1 hidden w-64 rounded-lg bg-slate-900 p-2.5 text-left text-[11px] font-normal leading-snug text-white shadow-xl group-hover:block">
                              <span className="block font-semibold">
                                {field.label}: {problem.message}
                              </span>
                              {problem.detail &&
                                problem.detail !== problem.message && (
                                  <span className="mt-1 block">
                                    {problem.detail}
                                  </span>
                                )}
                              {currentValue.trim() && (
                                <span className="mt-1 block opacity-75">
                                  Значение сейчас: «{currentValue.trim()}»
                                </span>
                              )}
                            </span>
                          </span>
                        )}
                        {reqCaption && (
                          <span
                            className={`ml-auto inline-flex shrink-0 items-center gap-1 rounded px-1.5 py-0.5 text-[11px] font-semibold ${
                              reqCaption.state === 'empty'
                                ? 'bg-blue-600 text-white'
                                : reqCaption.state === 'mismatch'
                                  ? 'bg-amber-100 text-amber-800'
                                  : 'bg-emerald-100 text-emerald-800'
                            }`}
                            title={
                              reqCaption.state === 'empty'
                                ? 'Требование из заявки — поле пока не заполнено'
                                : reqCaption.state === 'mismatch'
                                  ? 'Заполнено не по требованию из заявки'
                                  : 'Поле соответствует требованию из заявки'
                            }
                          >
                            <span>
                              {reqCaption.state === 'mismatch'
                                ? '⚠ '
                                : reqCaption.state === 'match'
                                  ? '✓ '
                                  : ''}
                              требование: {reqCaption.requiredValue}
                            </span>
                            {!tabReadOnly && (
                              <button
                                type="button"
                                aria-label={`Перенести значение требования «${reqCaption.requiredValue}» в поле «${field.label}»`}
                                title="Перенести значение из требования в поле"
                                disabled={patchMutation.isPending}
                                onClick={(event) => {
                                  event.preventDefault()
                                  event.stopPropagation()
                                  const value = reqCaption.requiredValue
                                  setDrafts((previous) => ({
                                    ...previous,
                                    [inputId]: value,
                                  }))
                                  patchMutation.mutate({
                                    tab: currentTab.key,
                                    row_id: row.id,
                                    field_key: field.key,
                                    value,
                                  })
                                }}
                                className={`-mr-0.5 inline-flex h-4 w-4 shrink-0 items-center justify-center rounded disabled:cursor-not-allowed disabled:opacity-50 ${
                                  reqCaption.state === 'empty'
                                    ? 'bg-white/25 text-white hover:bg-white/40'
                                    : reqCaption.state === 'mismatch'
                                      ? 'bg-amber-200/70 text-amber-900 hover:bg-amber-300'
                                      : 'bg-emerald-200/70 text-emerald-900 hover:bg-emerald-300'
                                }`}
                              >
                                <svg
                                  viewBox="0 0 16 16"
                                  className="h-3 w-3"
                                  fill="none"
                                  stroke="currentColor"
                                  strokeWidth="2"
                                  strokeLinecap="round"
                                  strokeLinejoin="round"
                                  aria-hidden="true"
                                >
                                  <path d="M12 3.5 4.5 11" />
                                  <path d="M9.5 11H4.5V6" />
                                </svg>
                              </button>
                            )}
                          </span>
                        )}
                      </span>
                      {isDatePickerField(field.key) ? (
                        <input
                          aria-label={field.label}
                          data-deal-field={`${currentTab.key}:${row.id}:${field.key}`}
                          type="date"
                          value={toDateInputValue(currentValue)}
                          disabled={tabReadOnly}
                          onChange={(event) => {
                            const next = fromDateInputValue(event.target.value)
                            setDrafts((previous) => ({
                              ...previous,
                              [inputId]: next,
                            }))
                            patchMutation.mutate({
                              tab: currentTab.key,
                              row_id: row.id,
                              field_key: field.key,
                              value: next || null,
                            })
                          }}
                          className={`mt-1.5 min-h-12 w-full rounded-lg border bg-white px-3 py-2.5 text-base disabled:bg-slate-50 disabled:text-slate-500 ${
                            problem?.kind === 'format'
                              ? 'border-red-400 bg-red-50 focus:border-red-500'
                              : problem?.kind === 'empty'
                                ? 'border-amber-400 focus:border-amber-500'
                                : 'border-slate-300 focus:border-slate-600'
                          }`}
                        />
                      ) : field.key === 'контрагент_оператор_эдо' ||
                        field.key === 'контрагент_роль' ? (
                        <select
                          aria-label={field.label}
                          data-deal-field={`${currentTab.key}:${row.id}:${field.key}`}
                          value={currentValue}
                          disabled={tabReadOnly}
                          onChange={(event) => {
                            const next = event.target.value
                            setDrafts((previous) => ({
                              ...previous,
                              [inputId]: next,
                            }))
                            patchMutation.mutate({
                              tab: currentTab.key,
                              row_id: row.id,
                              field_key: field.key,
                              value: next || null,
                            })
                          }}
                          className={`mt-1.5 min-h-12 w-full rounded-lg border bg-white px-3 py-2.5 text-base disabled:bg-slate-50 disabled:text-slate-500 ${
                            problem?.kind === 'format'
                              ? 'border-red-400 bg-red-50 focus:border-red-500'
                              : problem?.kind === 'empty'
                                ? 'border-amber-400 focus:border-amber-500'
                                : 'border-slate-300 focus:border-slate-600'
                          }`}
                        >
                          <option value="">
                            {field.key === 'контрагент_роль'
                              ? '— не указана —'
                              : '— не указан —'}
                          </option>
                          {(field.key === 'контрагент_роль'
                            ? COUNTERPARTY_ROLES
                            : ['СБИС', 'Диадок', 'Астрал', 'Такском']
                          ).map((option) => (
                            <option key={option} value={option}>
                              {option}
                            </option>
                          ))}
                          {currentValue &&
                            !(field.key === 'контрагент_роль'
                              ? (COUNTERPARTY_ROLES as readonly string[])
                              : ['СБИС', 'Диадок', 'Астрал', 'Такском']
                            ).includes(currentValue) && (
                              <option value={currentValue}>{currentValue}</option>
                            )}
                        </select>
                      ) : AUTOCOMPLETE_FIELD_KEYS.has(field.key) &&
                        !READONLY_TAB_KEYS.has(currentTab.key) ? (
                        <AutocompleteInput
                          fieldKey={field.key}
                          value={currentValue}
                          label={field.label}
                          dataDealField={`${currentTab.key}:${row.id}:${field.key}`}
                          disabled={tabReadOnly}
                          onChange={(next) =>
                            setDrafts((previous) => ({
                              ...previous,
                              [inputId]: next,
                            }))
                          }
                          onBlur={() => commitField(row.id, field)}
                          onCommit={(next) =>
                            commitField(row.id, field, next)
                          }
                          className={`mt-1.5 min-h-12 w-full rounded-lg border px-3 py-2.5 text-base disabled:bg-slate-50 disabled:text-slate-500 ${
                            problem?.kind === 'format'
                              ? 'border-red-400 bg-red-50 focus:border-red-500'
                              : problem?.kind === 'empty'
                                ? 'border-amber-400 focus:border-amber-500'
                                : 'border-slate-300 focus:border-slate-600'
                          }`}
                        />
                      ) : (
                        <input
                          aria-label={field.label}
                          data-deal-field={`${currentTab.key}:${row.id}:${field.key}`}
                          type="text"
                          value={currentValue}
                          placeholder="—"
                          onChange={(event) =>
                            setDrafts((previous) => ({
                              ...previous,
                              [inputId]: event.target.value,
                            }))
                          }
                          onBlur={() => commitField(row.id, field)}
                          onKeyDown={(event) => {
                            if (event.key === 'Enter') event.currentTarget.blur()
                          }}
                          disabled={tabReadOnly}
                          className={`mt-1.5 min-h-12 w-full rounded-lg border px-3 py-2.5 text-base disabled:bg-slate-50 disabled:text-slate-500 ${
                            problem?.kind === 'format'
                              ? 'border-red-400 bg-red-50 focus:border-red-500'
                              : problem?.kind === 'empty'
                                ? 'border-amber-400 focus:border-amber-500'
                                : 'border-slate-300 focus:border-slate-600'
                          }`}
                        />
                      )}
                      {problem && (
                        <span
                          className={`mt-1 block text-xs font-medium ${
                            problem.kind === 'format'
                              ? 'text-red-600'
                              : 'text-amber-600'
                          }`}
                        >
                          {problem.message}
                          {problem.kind === 'format'
                            ? ' — подробности по значку справа или в списке ошибок.'
                            : '.'}
                        </span>
                      )}
                      {currentTab.key === 'route' &&
                        field.key === 'точка_выгрузки' &&
                        unloadPoints.length > 0 && (
                          <span className="mt-1 block text-xs text-slate-500">
                            Все точки выгрузки:{' '}
                            {unloadPoints.map((point, index) => {
                              const etrn = etrnForUnloadPoint(point)
                              return (
                                <Fragment key={point.key}>
                                  {index > 0 && ' · '}
                                  <button
                                    type="button"
                                    title="Перейти к точке и её ЭТрН в «Пунктах маршрута» ниже"
                                    onClick={() =>
                                      document
                                        .getElementById('transport-documents-panel')
                                        ?.scrollIntoView({ block: 'start' })
                                    }
                                    className="font-medium text-blue-700 hover:underline"
                                  >
                                    {point.address || 'точка без адреса'} —{' '}
                                    {etrn
                                      ? `ЭТрН №${etrn.number || etrn.id}`
                                      : 'без ЭТрН'}
                                  </button>
                                </Fragment>
                              )
                            })}
                          </span>
                        )}
                    </div>
                  </Fragment>
                )
              })}
            </div>
          </div>
          )
        })}

        {currentTab.key !== OTHER_TAB_KEY && !tabReadOnly && (
          <div className="flex flex-wrap items-center gap-3 rounded-xl border-2 border-indigo-200 bg-indigo-50 p-3">
            {currentTab.key === 'counterparties' && (
              <>
                <button
                  type="button"
                  onClick={() => {
                    setSelectedInns([])
                    setSabyOpen(true)
                  }}
                  className="min-h-12 rounded-lg bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white shadow-sm hover:bg-indigo-700"
                >
                  Загрузить контрагентов из Saby
                </button>
                <span className="text-xs text-indigo-900/70">
                  Реквизиты подтянутся из входящих документов по ИНН
                </span>
              </>
            )}
            <button
              type="button"
              onClick={() => addRowMutation.mutate(currentTab.key)}
              disabled={addRowMutation.isPending}
              className={
                currentTab.key === 'counterparties'
                  ? 'flex min-h-16 items-center gap-2.5 rounded-xl bg-emerald-600 px-6 py-3 text-lg font-semibold text-white shadow-sm transition-colors hover:bg-emerald-700 disabled:cursor-not-allowed disabled:opacity-50'
                  : 'min-h-12 rounded-lg border-2 border-indigo-300 bg-white px-4 py-2.5 text-sm font-semibold text-indigo-800 shadow-sm hover:bg-indigo-100 disabled:cursor-not-allowed disabled:opacity-50'
              }
            >
              {currentTab.key === 'counterparties' ? (
                <>
                  <span aria-hidden="true" className="text-4xl font-black leading-none">
                    +
                  </span>
                  Добавить контрагента
                </>
              ) : (
                '+ Добавить запись'
              )}
            </button>
          </div>
        )}
      </div>

      {(error || patchMutation.isError) && (
        <p className="mt-3 text-sm text-red-600">
          {error || getErrorMessage(patchMutation.error)}
        </p>
      )}

      {sabyOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4">
          <div className="max-h-[90vh] w-full max-w-3xl overflow-auto rounded-lg bg-white p-6 shadow-xl">
            <div className="flex items-start justify-between gap-3">
              <div>
                <h2 className="text-lg font-semibold">
                  Контрагенты из входящих документов Saby
                </h2>
                <p className="mt-1 text-sm text-slate-600">
                  Выберите контрагентов — их реквизиты попадут в раздел
                  «Контрагенты» этого заказа. Вручную введённые поля не
                  перезаписываются.
                </p>
              </div>
              <button
                type="button"
                onClick={() => setSabyOpen(false)}
                className="text-2xl leading-none text-slate-400 hover:text-slate-700"
                aria-label="Закрыть"
              >
                ×
              </button>
            </div>

            <input
              type="text"
              value={sabySearch}
              onChange={(event) => setSabySearch(event.target.value)}
              placeholder="Поиск по названию или ИНН"
              className="mt-4 w-full rounded border border-slate-300 px-3 py-2 text-sm"
            />

            <div className="mt-3 max-h-96 space-y-1 overflow-auto rounded border border-slate-200 p-2">
              {sabyQuery.isLoading && (
                <p className="p-2 text-sm text-slate-600">Загружаем из Saby…</p>
              )}
              {sabyQuery.isError && (
                <p className="p-2 text-sm text-red-600">
                  {getErrorMessage(sabyQuery.error)}
                </p>
              )}
              {sabyQuery.data
                ?.filter((party: SabyCounterparty) => {
                  const needle = sabySearch.trim().toLowerCase()
                  if (!needle) return true
                  return [party.name, party.full_name, party.inn]
                    .join(' ')
                    .toLowerCase()
                    .includes(needle)
                })
                .map((party: SabyCounterparty) => {
                  const checked = selectedInns.includes(party.inn)
                  return (
                    <label
                      key={`${party.inn}-${party.kpp}`}
                      className="flex cursor-pointer items-start gap-2 rounded p-2 text-sm hover:bg-slate-50"
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() =>
                          setSelectedInns((previous) =>
                            checked
                              ? previous.filter((inn) => inn !== party.inn)
                              : [...previous, party.inn],
                          )
                        }
                        className="mt-0.5"
                      />
                      <span className="flex-1">
                        <span className="font-medium">
                          {party.name || party.full_name}
                        </span>
                        <span className="ml-2 text-xs text-slate-500">
                          {party.inn}
                          {party.kpp ? ` / ${party.kpp}` : ''} · {party.kind}
                        </span>
                        <span className="block text-xs text-slate-500">
                          {party.documents_count} док. · последний{' '}
                          {party.last_document_date}
                        </span>
                      </span>
                    </label>
                  )
                })}
            </div>

            <div className="mt-4 flex flex-wrap justify-end gap-2">
              <button
                type="button"
                onClick={() => setSabyOpen(false)}
                className="rounded border border-slate-300 px-3 py-2 text-sm text-slate-700 hover:bg-slate-50"
              >
                Отмена
              </button>
              <button
                type="button"
                disabled={selectedInns.length === 0 || sabyMutation.isPending}
                onClick={() => sabyMutation.mutate(selectedInns)}
                className="rounded bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
              >
                Добавить выбранные ({selectedInns.length})
              </button>
            </div>
            {sabyQuery.data?.length === 0 && (
              <p className="mt-2 text-sm text-slate-500">
                Входящих документов за последний год не найдено.
              </p>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
