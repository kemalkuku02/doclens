import type { Mode, Types } from '../api/client'
export function money(value?: string | null, sign = false, currency: string | null = 'RUB') {
  if (value == null || !/^[-+]?\d+\.\d{2}$/.test(value)) return '—'
  const [whole, decimals] = value.replace(/^[-+]/, '').split('.')
  const group = whole?.replace(/\B(?=(\d{3})+(?!\d))/g, '\u00A0')
  const prefix = value.startsWith('-') ? '−' : sign && value !== '0.00' ? '+' : ''
  const symbol = currency === 'RUB' ? '₽' : currency
  return prefix + group + ',' + decimals + (symbol ? '\u00A0' + symbol : '')
}
export const day = (value?: string | null) =>
  value ? value.slice(0, 10).split('-').reverse().join('.') : '—'
export const when = (value: string) =>
  new Intl.DateTimeFormat('ru-RU', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(value))
export const mode = (m?: Mode | null) =>
  m === 'three_way' ? 'С приёмкой' : m === 'two_way' ? 'С заказом' : '—'
export const checkLabels: Record<Types['CheckStatus'], string> = {
  not_run: 'Без заказа',
  blocked: 'На проверке',
  differences: 'Расхождения',
  matched: 'Совпало',
}
export const decisions: Record<Types['DecisionStatus'], string> = {
  pending: 'Ожидает решения',
  accepted: 'Согласован',
  disputed: 'Оспорен',
}
export const states: Record<Types['State'], string> = {
  queued: 'В очереди',
  processing: 'Обработка',
  ready: 'Обработан',
  failed: 'Ошибка',
  cancelled: 'Отменён',
}
export const plural = (n: number, one: string, two: string, many: string) =>
  n % 100 >= 11 && n % 100 <= 14 ? many : n % 10 === 1 ? one : n % 10 > 1 && n % 10 < 5 ? two : many
