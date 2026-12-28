import type { Field, Types } from '../../api/client'
import { day, money } from '../../app/format'

export const labels: Record<string, string> = {
  fragment: 'Фрагмент таблицы',
  number: 'Номер счёта',
  date: 'Дата счёта',
  supplier_name: 'Поставщик',
  supplier_inn: 'ИНН поставщика',
  currency: 'Валюта',
  vat_included: 'Режим НДС',
  total: 'Сумма счёта',
  vat_total: 'Сумма НДС',
  discount: 'Скидка',
  sku: 'Артикул',
  name: 'Наименование',
  qty: 'Количество',
  unit: 'Единица',
  price: 'Цена',
  line_total: 'Сумма строки',
  vat_rate: 'Ставка НДС',
}
export const fieldLabel = (f: Field) => labels[f.field_type] ?? f.field_type
export const isMoney = (type: string) =>
  ['price', 'line_total', 'total', 'vat_total', 'discount'].includes(type)
export function display(
  type: string,
  value: Types['Scalar'] | undefined,
  currency: string | null = 'RUB',
) {
  if (value == null) return 'Нет данных'
  if (isMoney(type)) return money(String(value), false, currency)
  if (type === 'date') return day(String(value))
  if (type === 'vat_included') return value ? 'Включён' : 'Без НДС'
  if (type === 'vat_rate') return String(value).replace('.', ',') + ' %'
  return String(value)
}
export function inputValue(f: Field) {
  if (f.effective_value == null) return ''
  const text = String(f.effective_value)
  return isMoney(f.field_type) || f.field_type === 'vat_rate' ? text.replace('.', ',') : text
}
export function parseInput(type: string, input: string) {
  const text = input.trim()
  if (!text) throw Error('Введите значение по документу.')
  if (type === 'qty') {
    if (!/^[1-9][0-9]{0,9}$/.test(text) || Number(text) > 1_000_000_000)
      throw Error('Введите целое положительное количество до 1 000 000 000.')
    return Number(text)
  }
  if (type === 'vat_included') return text === 'true'
  if (isMoney(type) || type === 'vat_rate') {
    if (!/^(?:[0-9]{1,18}|[0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3}){1,5})(?:[,.][0-9]{1,2})?$/.test(text))
      throw Error('Укажите число с точностью до двух знаков после запятой.')
    const [whole = '', part = ''] = text.replace(/[ \u00a0\u202f]/g, '').split(/[.,]/)
    return whole.replace(/^0+(?=\d)/, '') + '.' + part.padEnd(2, '0')
  }
  return text
}
export const isUncertain = (f: Field) => f.verification === 'unreviewed' && f.status !== 'parsed'
