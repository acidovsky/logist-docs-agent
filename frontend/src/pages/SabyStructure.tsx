import type { ReactNode } from 'react'

// Страница со структурой документов Saby: модель, связи, API и поток данных.
// Вся компоновка адаптивная — таблицы заменены карточками, чтобы помещаться
// на узких экранах без горизонтальной прокрутки.
export default function SabyStructure() {
  return (
    <section className="space-y-10">
      <div>
        <h1 className="text-2xl font-semibold">Структура документов Saby</h1>
        <p className="mt-1 text-sm text-slate-500">
          Внутреннее устройство документов СБИС, их взаимосвязи, методы API и путь данных в приложение.
        </p>
      </div>

      <DocumentModel />
      <DocumentChains />
      <ApiMethods />
      <DataFlow />
      <TypeSummary />
    </section>
  )
}

// --- Общие элементы ---

function Section({ title, subtitle, children }: { title: string; subtitle?: string; children: ReactNode }) {
  return (
    <div>
      <h2 className="text-lg font-semibold">{title}</h2>
      {subtitle && <p className="mt-1 text-sm text-slate-500">{subtitle}</p>}
      <div className="mt-4">{children}</div>
    </div>
  )
}

function Card({ children, tone = 'default' }: { children: ReactNode; tone?: 'default' | 'muted' }) {
  return (
    <div
      className={
        tone === 'muted'
          ? 'rounded-lg border border-dashed border-slate-300 bg-slate-50 p-4'
          : 'rounded-lg border border-slate-200 bg-white p-4'
      }
    >
      {children}
    </div>
  )
}

function FieldChip({ children }: { children: ReactNode }) {
  return (
    <span className="rounded bg-slate-100 px-2 py-1 text-sm text-slate-700">{children}</span>
  )
}

// --- 1. Внутренняя структура документа ---

function DocumentModel() {
  return (
    <Section
      title="1. Внутренняя структура документа"
      subtitle="Одна запись Saby — это реквизиты, участник-контрагент и файлы."
    >
      <div className="space-y-3">
        <Card>
          <div className="flex items-center justify-between gap-3">
            <span className="font-semibold">Документ</span>
            <span className="text-xs text-slate-400">запись в ЭДО-ящике компании</span>
          </div>
          <div className="mt-3 flex flex-wrap gap-2">
            <FieldChip>Идентификатор</FieldChip>
            <FieldChip>Тип</FieldChip>
            <FieldChip>Номер</FieldChip>
            <FieldChip>Дата</FieldChip>
            <FieldChip>Название</FieldChip>
            <FieldChip>Состояние</FieldChip>
            <FieldChip>Направление: Входящий / Исходящий</FieldChip>
            <FieldChip>Сумма</FieldChip>
          </div>
        </Card>

        <div className="grid gap-3 sm:grid-cols-2">
          <Card>
            <span className="font-semibold">Контрагент</span>
            <span className="ml-2 text-xs text-slate-400">участник документа</span>
            <ul className="mt-3 space-y-2 text-sm text-slate-700">
              <li>
                <span className="rounded bg-blue-50 px-2 py-0.5 font-medium text-blue-700">ЮЛ</span>
                <span className="ml-2">СвЮЛ — ИНН, КПП, название, адрес</span>
              </li>
              <li>
                <span className="rounded bg-blue-50 px-2 py-0.5 font-medium text-blue-700">ИП/ФЛ</span>
                <span className="ml-2">СвФЛ — ИНН, ФИО, адрес</span>
              </li>
            </ul>
          </Card>

          <Card>
            <span className="font-semibold">Файлы</span>
            <ul className="mt-3 space-y-2 text-sm text-slate-700">
              <li>PDF — печатная форма (СсылкаНаPDF)</li>
              <li>XML-архив — электронный оригинал (СсылкаНаАрхив)</li>
            </ul>
          </Card>
        </div>
      </div>
    </Section>
  )
}

// --- 2. Что из чего получается ---

function DocumentChains() {
  return (
    <Section
      title="2. Типы документов: что из чего получается"
      subtitle="Доступные типы образуют финансовую и транспортную цепочки."
    >
      <div className="space-y-4">
        <Card>
          <div className="text-xs font-medium uppercase text-slate-400">Транспортная цепочка</div>
          <Flow
            steps={[
              ['Заказ на перевозку', '«заявка» · TransportOrder'],
              ['Транспортная накладная', 'ConsignmentNote'],
            ]}
          />
        </Card>

        <Card>
          <div className="text-xs font-medium uppercase text-slate-400">Финансовая цепочка</div>
          <Flow
            steps={[
              ['Договор', 'ДоговорДок'],
              ['Счёт входящий', 'СчетВх'],
              ['Поступление / УПД', 'ДокОтгрВх'],
              ['Корректировка', 'КоррВх'],
              ['Акт сверки', 'АктСверкиДок'],
            ]}
          />
        </Card>

        <div className="rounded-lg border border-amber-200 bg-amber-50 p-4 text-sm text-amber-800">
          <span className="font-medium">Важно:</span> «Заявка» — это тип{' '}
          <code className="rounded bg-amber-100 px-1">TransportOrder</code> («Заказ на перевозку»).
          Отдельного типа «Назначение логисту» в API нет — это внутренняя операция Saby, а не документ.
        </div>
      </div>
    </Section>
  )
}

// Горизонтальная цепочка шагов, которая переносится на узком экране.
function Flow({ steps }: { steps: [string, string][] }) {
  return (
    <div className="mt-3 flex flex-wrap items-center gap-2">
      {steps.map(([name, code], index) => (
        <span key={code} className="flex items-center gap-2">
          <span className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-center">
            <span className="block text-sm font-medium text-slate-800">{name}</span>
            <span className="block text-xs text-slate-400">{code}</span>
          </span>
          {index < steps.length - 1 && <span className="text-slate-400">→</span>}
        </span>
      ))}
    </div>
  )
}

// --- 3. API Saby ---

const API_METHODS: { method: string; params: string; returns: string }[] = [
  {
    method: 'СБИС.СписокДокументов',
    params: 'Фильтр: Тип, Направление, ДатаС, ДатаПо',
    returns: 'Документ[] — Идентификатор, Тип, Номер, Дата, Название, Состояние, Контрагент',
  },
  {
    method: 'СБИС.ПрочитатьДокумент',
    params: 'Документ: Идентификатор',
    returns: 'полная карточка + СсылкаНаPDF, СсылкаНаАрхив',
  },
  {
    method: 'СБИС.ИнформацияОКонтрагенте',
    params: 'Участник: СвЮЛ/СвФЛ (ИНН + КПП)',
    returns: 'название, адрес, телефон, email, Тип (ЮЛ/ИП), ЭДО-ID',
  },
  {
    method: 'СБИС.СписокНашихОрганизаций',
    params: 'Фильтр: {}',
    returns: 'список наших организаций',
  },
  {
    method: 'СБИС.ИнформацияОВерсии',
    params: 'Параметр: {}',
    returns: 'версия API (например 2.1)',
  },
  {
    method: 'СБИС.ИнформацияОТекущемПользователе',
    params: 'Параметр: {}',
    returns: 'данные текущего пользователя',
  },
]

function ApiMethods() {
  return (
    <Section
      title="3. API Saby: методы"
      subtitle="JSON-RPC 2.0 на online.sbis.ru, токен в заголовке X-SBISAccessToken."
    >
      <div className="grid gap-3 sm:grid-cols-2">
        {API_METHODS.map((item) => (
          <Card key={item.method}>
            <code className="text-sm font-medium text-blue-700">{item.method}</code>
            <dl className="mt-2 space-y-1 text-sm text-slate-600">
              <div>
                <dt className="text-xs uppercase text-slate-400">Параметры</dt>
                <dd>{item.params}</dd>
              </div>
              <div>
                <dt className="text-xs uppercase text-slate-400">Возвращает</dt>
                <dd>{item.returns}</dd>
              </div>
            </dl>
          </Card>
        ))}
      </div>

      <ul className="mt-4 space-y-1 rounded-lg border border-slate-200 bg-white p-4 text-sm text-slate-600">
        <li>• <code>СписокДокументов</code> требует <code>Фильтр.Тип</code>: без него — ошибка.</li>
        <li>• Один ответ <code>СписокДокументов</code> возвращает до 25 документов.</li>
        <li>• Для <code>ИнформацияОКонтрагенте</code> по ЮЛ нужны и ИНН, и КПП.</li>
        <li>• Метода <code>APIGatewayObject.Echo</code> в реальном API нет — только в mock.</li>
      </ul>
    </Section>
  )
}

// --- 4. Поток данных ---

function DataFlow() {
  return (
    <Section
      title="4. Как данные Saby попадают в приложение"
      subtitle="Документы превращаются в контрагентов заказа и в страницу «Документы Saby»."
    >
      <div className="grid gap-3 md:grid-cols-3">
        <Card>
          <div className="text-xs font-medium uppercase text-slate-400">Saby API</div>
          <ul className="mt-2 space-y-1 text-sm text-slate-700">
            <li>СписокДокументов</li>
            <li>ПрочитатьДокумент</li>
            <li>ИнформацияОКонтрагенте</li>
          </ul>
        </Card>
        <Card>
          <div className="text-xs font-medium uppercase text-slate-400">Backend</div>
          <ul className="mt-2 space-y-1 text-sm text-slate-700">
            <li>saby_incoming / saby_import (кэш 15 мин)</li>
            <li><code>/api/saby/counterparties</code></li>
            <li><code>/api/saby/types</code></li>
            <li><code>/api/saby/documents</code></li>
            <li><code>/api/saby/documents/detail</code></li>
            <li><code>/api/saby/documents/file</code></li>
          </ul>
        </Card>
        <Card>
          <div className="text-xs font-medium uppercase text-slate-400">Frontend</div>
          <ul className="mt-2 space-y-1 text-sm text-slate-700">
            <li>Карточка заказа → вкладка «Контрагенты» (источник: saby)</li>
            <li>Страница «Документы Saby» → карточка → PDF/XML</li>
          </ul>
        </Card>
      </div>
    </Section>
  )
}

// --- 5. Сводная таблица (переделана в карточки) ---

const TYPES: { code: string; name: string; count: number; chain: string }[] = [
  { code: 'ConsignmentNote', name: 'Транспортная накладная', count: 23, chain: 'транспорт' },
  { code: 'TransportOrder', name: 'Заказ на перевозку («заявка»)', count: 15, chain: 'транспорт' },
  { code: 'ДокОтгрВх', name: 'УПД входящий / Поступление', count: 6, chain: 'финансы' },
  { code: 'СчетВх', name: 'Счёт входящий', count: 5, chain: 'финансы' },
  { code: 'КоррВх', name: 'Корректировка входящая', count: 4, chain: 'финансы' },
  { code: 'АктСверкиДок', name: 'Акт сверки', count: 2, chain: 'финансы' },
  { code: 'ДоговорДок', name: 'Договор', count: 2, chain: 'финансы' },
  { code: 'Доверенность', name: 'Доверенность', count: 0, chain: '—' },
]

function TypeSummary() {
  return (
    <Section
      title="5. Доступные типы документов"
      subtitle="Каждый тип — карточка, чтобы список помещался на любом экране."
    >
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {TYPES.map((item) => (
          <Card key={item.code}>
            <div className="flex items-start justify-between gap-2">
              <span className="text-sm font-medium text-slate-800">{item.name}</span>
              <span
                className={
                  item.count > 0
                    ? 'shrink-0 rounded-full bg-green-100 px-2 py-0.5 text-xs font-medium text-green-800'
                    : 'shrink-0 rounded-full bg-slate-100 px-2 py-0.5 text-xs text-slate-500'
                }
              >
                {item.count}
              </span>
            </div>
            <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
              <code className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-600">{item.code}</code>
              <span className="text-slate-400">{item.chain}</span>
            </div>
          </Card>
        ))}
      </div>
    </Section>
  )
}
