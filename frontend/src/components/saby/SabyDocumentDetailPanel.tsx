import { useEffect, useRef, useState, type ReactNode } from 'react'
import type { UseQueryResult } from '@tanstack/react-query'
import { getErrorMessage } from '../../api/client'
import { openSabyDocumentFile } from '../../api/deals'
import type { SabyDocumentDetail } from '../../api/types'
import { humanizeFieldKey } from './humanizeFieldKey'
import './saby-document-detail.css'

type JsonRecord = Record<string, unknown>

interface SabyDocumentDetailPanelProps {
  detailId: string
  query: UseQueryResult<SabyDocumentDetail, Error>
  onClose: () => void
  closeLabel?: string
}

interface DetailRowData {
  label: string
  value: string
  wide?: boolean
}

// Поля верхнего уровня, которые уже разложены по разделам карточки.
const HANDLED_RAW_KEYS = new Set([
  'Вложение',
  'Дата',
  'ДатаВремяСоздания',
  'ДокументОснование',
  'Идентификатор',
  'ИдентификаторПакета',
  'ИдентификаторСеанса',
  'Контрагент',
  'Название',
  'Направление',
  'НашаОрганизация',
  'Номер',
  'Ответственный',
  'Подразделение',
  'Подтип',
  'Примечание',
  'Расширение',
  'Регламент',
  'Редакция',
  'Событие',
  'Состояние',
  'Срок',
  'СсылкаВКабинет',
  'СсылкаДляКонтрагент',
  'СсылкаДляНашаОрганизация',
  'СсылкаНаHTML',
  'СсылкаНаPDF',
  'СсылкаНаАрхив',
  'Сумма',
  'СуммаБезНДС',
  'Тип',
  'Удален',
  'Этап',
])

// Проверяем, что значение является обычным объектом, а не массивом.
function isRecord(value: unknown): value is JsonRecord {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

// Преобразуем скалярное значение в читаемый текст.
function valueToText(value: unknown): string {
  if (value === null || value === undefined) return ''
  if (Array.isArray(value)) {
    return value.map(valueToText).filter(Boolean).join(', ')
  }
  if (isRecord(value)) {
    return Object.values(value).map(valueToText).filter(Boolean).join(', ')
  }
  return String(value).trim()
}

// Создаём строку карточки, пропуская пустые значения.
function makeRow(label: string, value: unknown, wide = false): DetailRowData | null {
  const text = valueToText(value)
  return text ? { label, value: text, wide } : null
}

// Убираем пустые строки из списка.
function compactRows(rows: Array<DetailRowData | null>): DetailRowData[] {
  return rows.filter((row): row is DetailRowData => row !== null)
}

// Получаем первый непустой текст из набора полей.
function firstText(record: JsonRecord, keys: string[]): string {
  for (const key of keys) {
    const text = valueToText(record[key])
    if (text) return text
  }
  return ''
}

// Короткое описание вложенного объекта для заголовка раскрывающегося блока.
function describeRecord(record: JsonRecord): string {
  const title = firstText(record, [
    'Название',
    'Наименование',
    'НазваниеПолное',
    'ФИО',
    'Имя',
    'Номер',
    'Тип',
  ])
  const date = firstText(record, ['ДатаВремя', 'Дата', 'ДатаВремяСоздания'])
  return [title, date].filter(Boolean).join(' · ')
}

// Проверяем, есть ли в объекте или массиве хоть одно непустое значение.
function hasMeaningfulValue(value: unknown): boolean {
  if (Array.isArray(value)) return value.some(hasMeaningfulValue)
  if (isRecord(value)) return Object.values(value).some(hasMeaningfulValue)
  return valueToText(value) !== ''
}

// Название действия события Saby (Принят, Получен, Выдан и т.п.).
function eventActionName(event: JsonRecord): string {
  const action = event.Действие
  return isRecord(action) ? valueToText(action.Название) : ''
}

// Название состояния из события.
function eventStateName(event: JsonRecord): string {
  const state = event.Состояние
  return isRecord(state) ? valueToText(state.Название) : ''
}

// ФИО исполнителя события одной строкой.
function eventExecutorName(event: JsonRecord): string {
  const executor = event.Исполнитель
  if (!isRecord(executor)) return ''
  return [executor.Фамилия, executor.Имя, executor.Отчество]
    .map(valueToText)
    .filter(Boolean)
    .join(' ')
}

// Событие с ошибкой или требующее внимания человека.
function isAttentionEvent(event: JsonRecord): boolean {
  const text = [
    valueToText(event.Название),
    eventActionName(event),
    eventStateName(event),
    valueToText(event.Комментарий),
  ]
    .join(' ')
    .toLowerCase()
  return ['ошиб', 'отклон', 'отказ', 'не обработан', 'требуется', 'не удалось'].some(
    (word) => text.includes(word),
  )
}

// Служебное событие без действия: ГИС ЭПД, QR-код и автоматические повторы
// этапов за одну минуту. Такие прячем под спойлер, чтобы не шумели.
function isServiceEvent(event: JsonRecord): boolean {
  if (eventActionName(event)) return false
  if (isAttentionEvent(event)) return false
  return true
}

// Панель карточки документа Saby с разложенными по разделам данными.
export function SabyDocumentDetailPanel({
  detailId,
  query,
  onClose,
  closeLabel = 'Закрыть',
}: SabyDocumentDetailPanelProps) {
  const [showRaw, setShowRaw] = useState(false)
  const panelRef = useRef<HTMLDivElement>(null)

  // При открытии нового документа показываем карточку на экране.
  useEffect(() => {
    panelRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }, [detailId])

  const detail = query.data
  const raw = detail?.raw ?? {}
  const counterparty = isRecord(raw.Контрагент) ? raw.Контрагент : null
  const ourOrganization = isRecord(raw.НашаОрганизация) ? raw.НашаОрганизация : null
  const responsible = isRecord(raw.Ответственный) ? raw.Ответственный : null
  const department = isRecord(raw.Подразделение) ? raw.Подразделение : null
  const regulation = isRecord(raw.Регламент) ? raw.Регламент : null
  const extensions = isRecord(raw.Расширение) ? raw.Расширение : null
  const revision = raw.Редакция
  const basis = raw.ДокументОснование
  const stage = raw.Этап
  const state = isRecord(raw.Состояние) ? raw.Состояние : null
  const attachments = Array.isArray(raw.Вложение) ? raw.Вложение : []
  const events = Array.isArray(raw.Событие) ? raw.Событие : []
  const eventRecords = events.filter(isRecord)
  const importantEvents = eventRecords.filter((event) => !isServiceEvent(event))
  const serviceEvents = eventRecords.filter(isServiceEvent)
  const lastImportantEvent = importantEvents[importantEvents.length - 1]
  const currentStateName = state ? valueToText(state.Название) : ''
  const isFinalState =
    valueToText(state?.Код) === '7' || /заверш/i.test(currentStateName)
  const restRaw = Object.fromEntries(
    Object.entries(raw).filter(([key]) => !HANDLED_RAW_KEYS.has(key)),
  )
  const linkEntries = Object.fromEntries(
    Object.entries(raw).filter(([key]) => key.startsWith('Ссылка')),
  )

  const mainRows = compactRows(
    detail
      ? [
          makeRow('Наименование', detail.name || raw.Название, true),
          makeRow('Номер', detail.number || raw.Номер),
          makeRow('Дата документа', detail.date || raw.Дата),
          makeRow(
            'Тип документа',
            [detail.type_name, detail.type].filter(Boolean).join(' · '),
          ),
          makeRow('Состояние', detail.state || state?.Название),
          makeRow('Сумма', raw.Сумма),
          makeRow('Сумма без НДС', raw.СуммаБезНДС),
          makeRow('Направление', raw.Направление),
          makeRow('Подтип', raw.Подтип),
          makeRow('Срок', raw.Срок),
          makeRow('Дата и время создания', raw.ДатаВремяСоздания),
          makeRow('Удалён', raw.Удален),
          makeRow('Примечание', raw.Примечание, true),
        ]
      : [],
  )

  const serviceRows = compactRows([
    makeRow('Идентификатор', raw.Идентификатор),
    makeRow('Идентификатор пакета', raw.ИдентификаторПакета),
    makeRow('Идентификатор сеанса', raw.ИдентификаторСеанса),
    makeRow('Код состояния', state?.Код),
    makeRow('Внешний тип', raw.Тип),
  ])

  return (
    <div className="sd-panel" ref={panelRef}>
      <div className="sd-panel__header">
        <div>
          <h2 className="sd-panel__title">Карточка документа</h2>
          {detail && <p className="sd-panel__subtitle">{detail.name}</p>}
        </div>
        <button type="button" onClick={onClose} className="sd-panel__close">
          {closeLabel}
        </button>
      </div>

      <div className="sd-panel__body">
        {query.isLoading && <p className="text-slate-600">Загрузка карточки…</p>}
        {query.isError && <p className="text-red-600">{getErrorMessage(query.error)}</p>}

        {detail && (
          <>
            <div className="sd-actions">
              {detail.pdf_url && (
                <button
                  type="button"
                  onClick={() => openSabyDocumentFile(detailId, 'pdf')}
                  className="sd-action sd-action--primary"
                >
                  Скачать PDF
                </button>
              )}
              {detail.archive_url && (
                <button
                  type="button"
                  onClick={() => openSabyDocumentFile(detailId, 'archive')}
                  className="sd-action"
                >
                  Скачать архив (XML)
                </button>
              )}
              <span className="sd-actions__hint">
                {attachments.length > 0 ? `Вложений: ${attachments.length}` : 'Без вложений'}
                {events.length > 0 ? ` · Событий: ${events.length}` : ''}
              </span>
            </div>

            <DetailSection title="Основные реквизиты">
              <DetailGrid rows={mainRows} />
            </DetailSection>

            {counterparty && hasMeaningfulValue(counterparty) && (
              <DetailSection title="Контрагент">
                <DataFields data={counterparty} />
              </DetailSection>
            )}

            {ourOrganization && hasMeaningfulValue(ourOrganization) && (
              <DetailSection title="Наша организация">
                <DataFields data={ourOrganization} />
              </DetailSection>
            )}

            {(responsible || department || regulation) && (
              <DetailSection title="Ответственные">
                {responsible && hasMeaningfulValue(responsible) && (
                  <SubGroup title="Ответственный">
                    <DataFields data={responsible} />
                  </SubGroup>
                )}
                {department && hasMeaningfulValue(department) && (
                  <SubGroup title="Подразделение">
                    <DataFields data={department} />
                  </SubGroup>
                )}
                {regulation && hasMeaningfulValue(regulation) && (
                  <SubGroup title="Регламент">
                    <DataFields data={regulation} />
                  </SubGroup>
                )}
              </DetailSection>
            )}

            {basis !== undefined && hasMeaningfulValue(basis) && (
              <DetailSection title="Документ-основание">
                <ValueView value={basis} label="Основание" />
              </DetailSection>
            )}

            {attachments.length > 0 && (
              <DetailSection title="Вложения" count={attachments.length}>
                <p className="sd-section__hint">
                  Раскройте вложение, чтобы увидеть файл, подписи и служебные данные.
                </p>
                <ValueView value={attachments} label="Вложение" openFirst />
              </DetailSection>
            )}

            {events.length > 0 && (
              <DetailSection title="Ход документа" count={importantEvents.length}>
                {lastImportantEvent && !isFinalState && (
                  <p className="mb-3 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900">
                    Документ сейчас:{' '}
                    <strong>{currentStateName || 'в обработке'}</strong>.
                    Последнее осмысленное действие:{' '}
                    {eventActionName(lastImportantEvent) ||
                      valueToText(lastImportantEvent.Название)}{' '}
                    — {valueToText(lastImportantEvent.ДатаВремя)}. Если дальше
                    не движется, шаг за сотрудником или контрагентом.
                  </p>
                )}
                {importantEvents.length > 0 ? (
                  <div className="space-y-2">
                    {importantEvents.map((event, index) => {
                      const action = eventActionName(event)
                      const executor = eventExecutorName(event)
                      const stateName = eventStateName(event)
                      const comment = valueToText(event.Комментарий)
                      const attention = isAttentionEvent(event)
                      return (
                        <div
                          key={index}
                          className={`flex flex-wrap items-start justify-between gap-2 rounded-lg border px-3 py-2 ${
                            attention
                              ? 'border-red-300 bg-red-50'
                              : 'border-slate-200 bg-white'
                          }`}
                        >
                          <div>
                            <p className="text-sm font-medium text-slate-800">
                              {valueToText(event.Название) || `Событие ${index + 1}`}
                              {action && (
                                <span className="ml-2 rounded bg-blue-50 px-1.5 py-0.5 text-xs font-medium text-blue-700">
                                  {action}
                                </span>
                              )}
                              {attention && (
                                <span className="ml-2 rounded bg-red-100 px-1.5 py-0.5 text-xs font-medium text-red-700">
                                  требует внимания
                                </span>
                              )}
                            </p>
                            <p className="mt-0.5 text-xs text-slate-500">
                              {valueToText(event.ДатаВремя)}
                              {executor && ` · ${executor}`}
                              {stateName && ` · ${stateName}`}
                              {comment && !comment.startsWith('УИД ')
                                ? ` · ${comment}`
                                : ''}
                            </p>
                          </div>
                        </div>
                      )
                    })}
                  </div>
                ) : (
                  <p className="sd-section__hint">
                    Осмысленных действий пока нет — только автоматика ниже.
                  </p>
                )}
                {serviceEvents.length > 0 && (
                  <details className="mt-3">
                    <summary className="cursor-pointer text-sm text-slate-600">
                      Служебные события ({serviceEvents.length}) — ГИС ЭПД, QR и
                      автоматические повторы
                    </summary>
                    <div className="mt-2">
                      <ValueView value={serviceEvents} label="Служебное событие" />
                    </div>
                  </details>
                )}
              </DetailSection>
            )}

            <DetailSection title="Служебные данные">
              {serviceRows.length > 0 && <DetailGrid rows={serviceRows} />}
              {revision !== undefined && hasMeaningfulValue(revision) && (
                <SubGroup title="Редакция">
                  <ValueView value={revision} label="Редакция" />
                </SubGroup>
              )}
              {extensions && hasMeaningfulValue(extensions) && (
                <SubGroup title="Признаки документа">
                  <DataFields data={extensions} />
                </SubGroup>
              )}
              {stage !== undefined && hasMeaningfulValue(stage) && (
                <SubGroup title="Этап">
                  <ValueView value={stage} label="Этап" />
                </SubGroup>
              )}
              {Object.keys(linkEntries).length > 0 && (
                <SubGroup title="Ссылки">
                  <DataFields data={linkEntries} />
                </SubGroup>
              )}
            </DetailSection>

            {Object.keys(restRaw).length > 0 && (
              <DetailSection title="Прочие поля">
                <DataFields data={restRaw} />
              </DetailSection>
            )}

            <div className="sd-json">
              <button
                type="button"
                onClick={() => setShowRaw((value) => !value)}
                className="sd-json__toggle"
              >
                {showRaw ? 'Скрыть исходные данные (JSON)' : 'Показать исходные данные (JSON)'}
              </button>
              {showRaw && <pre className="sd-json__code">{JSON.stringify(raw, null, 2)}</pre>}
            </div>
          </>
        )}
      </div>
    </div>
  )
}

// Раздел карточки с заголовком и количеством записей.
function DetailSection({
  title,
  count,
  children,
}: {
  title: string
  count?: number
  children: ReactNode
}) {
  return (
    <section className="sd-section">
      <div className="sd-section__header">
        <h3 className="sd-section__title">{title}</h3>
        {count !== undefined && <span className="sd-section__count">{count}</span>}
      </div>
      {children}
    </section>
  )
}

// Подзаголовок внутри раздела.
function SubGroup({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="sd-subgroup">
      <h4 className="sd-subgroup__title">{title}</h4>
      {children}
    </div>
  )
}

// Сетка простых пар «название — значение».
function DetailGrid({ rows }: { rows: DetailRowData[] }) {
  if (rows.length === 0) return <p className="sd-empty">Нет данных</p>
  return (
    <dl className="sd-grid">
      {rows.map((row) => (
        <div key={row.label} className={row.wide ? 'sd-field sd-field--wide' : 'sd-field'}>
          <dt className="sd-field__label">{row.label}</dt>
          <dd className="sd-field__value">{row.value}</dd>
        </div>
      ))}
    </dl>
  )
}

// Произвольный объект: все скалярные поля видны, вложенные объекты показаны группами.
function DataFields({ data }: { data: JsonRecord }) {
  const entries = Object.entries(data).filter(([, value]) => hasMeaningfulValue(value))
  if (entries.length === 0) return <p className="sd-empty">Нет данных</p>

  return (
    <dl className="sd-fields">
      {entries.map(([key, value]) => {
        const wide = isRecord(value) || Array.isArray(value)
        return (
          <div key={key} className={wide ? 'sd-field sd-field--wide' : 'sd-field'}>
            <dt className="sd-field__label">{humanizeFieldKey(key)}</dt>
            <dd className="sd-field__value">
              <ValueView value={value} label={key} />
            </dd>
          </div>
        )
      })}
    </dl>
  )
}

// Проверяем, что строка является http-ссылкой.
function isHttpUrl(value: string): boolean {
  return /^https?:\/\//.test(value)
}

// Копируем текст в буфер обмена. Сначала пробуем Clipboard API,
// затем запасной способ через скрытое поле.
async function copyToClipboard(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch {
    // Переходим к запасному способу.
  }

  try {
    const area = document.createElement('textarea')
    area.value = text
    area.setAttribute('readonly', '')
    area.style.position = 'fixed'
    area.style.opacity = '0'
    document.body.appendChild(area)
    area.select()
    const copied = document.execCommand('copy')
    document.body.removeChild(area)
    return copied
  } catch {
    return false
  }
}

// Ссылка в карточке: вместо длинного адреса показываем кнопки
// «Открыть» (в новом окне) и «Копировать URL» (в буфер обмена).
function LinkValue({ url }: { url: string }) {
  const [status, setStatus] = useState<'idle' | 'copied' | 'error'>('idle')
  const resetTimer = useRef<number | null>(null)

  useEffect(() => {
    return () => {
      if (resetTimer.current !== null) window.clearTimeout(resetTimer.current)
    }
  }, [])

  async function handleCopy(): Promise<void> {
    const copied = await copyToClipboard(url)
    setStatus(copied ? 'copied' : 'error')
    if (resetTimer.current !== null) window.clearTimeout(resetTimer.current)
    resetTimer.current = window.setTimeout(() => setStatus('idle'), 2000)
  }

  const copyLabel =
    status === 'copied'
      ? 'Скопировано'
      : status === 'error'
        ? 'Не скопировано'
        : 'Копировать URL'

  return (
    <span className="sd-link-actions">
      <a
        className="sd-link-button"
        href={url}
        target="_blank"
        rel="noreferrer"
        title="Открыть ссылку в новом окне"
      >
        Открыть
      </a>
      <button
        type="button"
        className="sd-link-button"
        onClick={handleCopy}
        title={url}
      >
        {copyLabel}
      </button>
    </span>
  )
}

// Значение поля: строка, объект или список раскрывающихся записей.
function ValueView({
  value,
  label,
  openFirst = false,
}: {
  value: unknown
  label: string
  openFirst?: boolean
}) {
  if (Array.isArray(value)) {
    if (value.length === 0) return <span className="sd-empty">—</span>
    if (value.every((item) => !isRecord(item) && !Array.isArray(item))) {
      const texts = value.map(valueToText).filter(Boolean)
      if (texts.length > 0 && texts.every(isHttpUrl)) {
        return (
          <span className="sd-link-list">
            {texts.map((text) => (
              <LinkValue key={text} url={text} />
            ))}
          </span>
        )
      }
      return <span className="sd-value">{texts.join(', ')}</span>
    }

    return (
      <div className="sd-fold-list">
        {value.map((item, index) => {
          const record = isRecord(item) ? item : null
          const summary = record ? describeRecord(record) : valueToText(item)
          return (
            <details
              key={`${label}-${index}`}
              className="sd-fold"
              open={openFirst && index === 0}
            >
              <summary className="sd-fold__summary">
                <span className="sd-fold__title">{summary || `${label} ${index + 1}`}</span>
                <span className="sd-fold__meta">
                  {label} {index + 1}
                </span>
              </summary>
              <div className="sd-fold__body">
                {record ? <DataFields data={record} /> : <span>{valueToText(item) || '—'}</span>}
              </div>
            </details>
          )
        })}
      </div>
    )
  }

  if (isRecord(value)) return <DataFields data={value} />
  if (typeof value === 'string' && isHttpUrl(value)) {
    return <LinkValue url={value} />
  }
  return <span className="sd-value">{valueToText(value) || '—'}</span>
}
