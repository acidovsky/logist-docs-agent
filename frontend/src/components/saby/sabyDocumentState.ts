// Состояния документов Saby: единые подписи и тона для страницы
// «Документы Saby» и блока «ЭТрН и транспортные документы» в заказе.
export type SabyStateTone =
  | 'hot'
  | 'warm'
  | 'progress'
  | 'almost'
  | 'done'
  | 'neutral'

// Сокращаем длинные состояния, чтобы колонка/бейдж оставались компактными.
export const SABY_STATE_LABELS: Record<string, string> = {
  'Выполнение завершено успешно': 'Завершено успешно',
  'Документ редактируется': 'Черновик',
}

const SABY_STATE_TONES: Record<string, SabyStateTone> = {
  Заявка: 'hot',
  Новый: 'hot',
  Черновик: 'hot',
  'Документ редактируется': 'hot',
  Создан: 'hot',
  'В пути': 'warm',
  Отправлен: 'warm',
  'На согласовании': 'warm',
  'В обработке': 'progress',
  Обрабатывается: 'progress',
  'В работе': 'progress',
  Доставлен: 'almost',
  Подписан: 'almost',
  Принят: 'almost',
  'Выполнение завершено успешно': 'done',
  'Завершено успешно': 'done',
  Выполнен: 'done',
}

export function sabyStateLabel(state: string): string {
  const text = String(state ?? '').trim()
  return SABY_STATE_LABELS[text] ?? (text || '—')
}

export function sabyStateTone(state: string): SabyStateTone {
  const text = String(state ?? '').trim()
  return SABY_STATE_TONES[text] ?? 'neutral'
}
