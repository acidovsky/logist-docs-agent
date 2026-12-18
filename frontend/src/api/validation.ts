import { client } from './client'

// Правила ошибок валидации: что считается ошибкой в карточке заказа
// и в списке заказов. by_status — переопределения для отдельных статусов.
export interface ValidationSettings {
  checks: Record<string, boolean>
  by_status: Record<string, Record<string, boolean>>
}

// Все проверки системы: ключ совпадает с бэкендом (validation_settings.py).
export const VALIDATION_CHECKS: {
  key: string
  label: string
  hint: string
  group: 'format' | 'empty'
}[] = [
  { key: 'format_inn', label: 'ИНН', hint: '10 или 12 цифр', group: 'format' },
  { key: 'format_phone', label: 'Телефон', hint: 'минимум 10 цифр', group: 'format' },
  { key: 'format_bik', label: 'БИК', hint: 'ровно 9 цифр', group: 'format' },
  { key: 'format_account', label: 'Расчётный счёт', hint: 'ровно 20 цифр', group: 'format' },
  { key: 'format_plate', label: 'Госномер', hint: 'формат А123ВС77', group: 'format' },
  { key: 'format_date', label: 'Дата', hint: 'ДД.ММ.ГГГГ или ГГГГ-ММ-ДД', group: 'format' },
  { key: 'empty_transportations', label: 'Перевозки', hint: 'номер, дата, направление ТРН', group: 'empty' },
  { key: 'empty_counterparties', label: 'Контрагенты', hint: 'роль, название, ИНН', group: 'empty' },
  { key: 'empty_drivers', label: 'Водители', hint: 'ФИО, ИНН, ВУ', group: 'empty' },
  { key: 'empty_vehicles', label: 'Транспорт', hint: 'VIN, госномер, марка', group: 'empty' },
  { key: 'empty_cargo', label: 'Груз', hint: 'наименование, масса, места', group: 'empty' },
  { key: 'empty_route', label: 'Маршрут', hint: 'точки и даты загрузки/выгрузки', group: 'empty' },
  { key: 'empty_cost', label: 'Стоимость', hint: 'тип операции и суммы', group: 'empty' },
  { key: 'empty_events', label: 'События', hint: 'дата, тип и действие', group: 'empty' },
]

// Текущие правила (доступны всем: нужны для подсветки ошибок).
export async function getValidationSettings(): Promise<ValidationSettings> {
  const response = await client.get<ValidationSettings>(
    '/admin/validation-settings',
  )
  return response.data
}

// Сохранить правила целиком (только администратор).
export async function saveValidationSettings(
  data: ValidationSettings,
): Promise<ValidationSettings> {
  const response = await client.put<ValidationSettings>(
    '/admin/validation-settings',
    data,
  )
  return response.data
}
