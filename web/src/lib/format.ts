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
