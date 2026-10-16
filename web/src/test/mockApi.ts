import { vi } from 'vite-plus/test'
import type { Profile, RunSync } from '@/lib/types'

export const inSync: RunSync = {
  in_sync: true,
  tracker: { status: 'done', expected: 'done', in_sync: true, url: 'https://github.com/acme/sandbox/issues/2' },
  mr: { state: 'open', expected: 'open', in_sync: true, url: 'https://github.com/acme/sandbox/pull/17', head_sha: 'abc123' },
  checked_at: '2026-10-10T12:00:00Z',
}

export const liveProfile: Profile = {
  profile: 'live',
  tracker: 'github',
  codehost: 'github',
  harness: 'claude_code',
  model_plan: 'ollama/gemma4:latest',
  model_implement: 'ollama/gemma4:latest',
}

/** Every call of the api object, each answering something harmless unless a test says otherwise. */
export function apiMock() {
  return {
    profile: vi.fn().mockResolvedValue(liveProfile),
    tickets: vi.fn().mockResolvedValue([]),
    startRun: vi.fn(),
    runs: vi.fn(),
    run: vi.fn(),
    runSync: vi.fn().mockResolvedValue(inSync),
    runTrace: vi.fn().mockResolvedValue({ entries: [] }),
    reapplyStatus: vi.fn().mockResolvedValue(inSync),
    act: vi.fn(),
  }
}

/** Puts the harmless answers back after a test called `vi.resetAllMocks()`. */
export function restoreDefaults(api: ReturnType<typeof apiMock>) {
  api.profile.mockResolvedValue(liveProfile)
  api.runSync.mockResolvedValue(inSync)
  api.runTrace.mockResolvedValue({ entries: [] })
  api.reapplyStatus.mockResolvedValue(inSync)
}
