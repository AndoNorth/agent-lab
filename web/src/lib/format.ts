import type { Profile } from './types'

export function formatDuration(ms: number | null): string {
  if (ms === null) return ''
  return ms < 1000 ? `${ms}ms` : `${(ms / 1000).toFixed(1)}s`
}

/** `LIVE · github/github · ollama/<model>` (tracker, code host, implement model), or `MOCK`. */
export function profileLabel(profile: Profile): string {
  if (profile.profile === 'mock') return 'MOCK'
  const parts = ['LIVE', `${profile.tracker ?? '?'}/${profile.codehost ?? '?'}`]
  if (profile.model_implement) parts.push(profile.model_implement)
  return parts.join(' · ')
}

/** A wall-clock time for a countdown target, `14:05:09` (`14:05` without seconds), in the viewer's own zone. */
export function formatClock(iso: string, seconds = true): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return seconds
    ? date.toLocaleTimeString('en-GB')
    : date.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
}

/** What is left until `iso`, from `now` (ms), as `45s` or `3 min`, or null once it has passed. */
export function timeLeft(iso: string, now: number): string | null {
  const ms = new Date(iso).getTime() - now
  if (Number.isNaN(ms) || ms <= 0) return null
  const s = Math.ceil(ms / 1000)
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)} min ${s % 60}s`
}

/** When a run started, `16 Oct, 14:05`, in the viewer's own zone. */
export function formatStarted(iso: string | null): string {
  if (!iso) return ''
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return date.toLocaleString('en-GB', {
    day: 'numeric',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
  })
}
