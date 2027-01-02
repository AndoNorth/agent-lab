import type { Metric } from './types'

export const METRICS_WINDOWS = [
  { key: '1h', label: '1 hour' },
  { key: '24h', label: '24 hours' },
  { key: '7d', label: '7 days' },
  { key: '30d', label: '30 days' },
  { key: '90d', label: '90 days' },
] as const

/** A share as a whole percent, or null when the API has no value, so a gap never reads as 0%. */
export function percent(metric: Metric | undefined): string | null {
  if (!metric || metric.value === null) return null
  return `${Math.round(metric.value * 100)}%`
}

export function dollars(metric: Metric | undefined): string | null {
  if (!metric || metric.value === null) return null
  return `$${metric.value.toFixed(2)}`
}

/** A wait in milliseconds as `45s`, `12 min` or `3.4 h`. */
export function formatWait(ms: number | null): string {
  if (ms === null) return 'no data'
  const s = ms / 1000
  if (s < 60) return `${Math.round(s)}s`
  if (s < 3600) return `${Math.round(s / 60)} min`
  return `${(s / 3600).toFixed(1)} h`
}
