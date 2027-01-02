import { vi } from 'vite-plus/test'
import type { DevConfig, Profile, Rate, RunSync, TargetList } from '@/lib/types'

export const inSync: RunSync = {
  in_sync: true,
  tracker: {
    status: 'done',
    expected: 'done',
    in_sync: true,
    url: 'https://github.com/acme/sandbox/issues/2',
  },
  mr: {
    state: 'open',
    expected: 'open',
    in_sync: true,
    url: 'https://github.com/acme/sandbox/pull/17',
    head_sha: 'abc123',
  },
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

export const noViews = { groups: [], sprints: [], default_group: null, default_sprint: null }

export const sandboxOnly: TargetList = {
  default: 'sandbox',
  targets: [{ id: 'sandbox', name: 'Sandbox', kind: 'sandbox', workdirs: ['.'], write: true }],
}

export const idleRate: Rate = {
  used: 1,
  cap: 5,
  window_s: 3600,
  resets_in_s: 3000,
  llm_blocked_until: null,
  window_tokens: 0,
  tpm_limit: 600000,
}

export const mockDevConfig: DevConfig = {
  profile: 'mock',
  tpm_limit: 600000,
  max_concurrent: 1,
  window_tokens: 0,
  blocked_until: null,
  links: { temporal_ui: 'http://localhost:8233', n8n: 'http://localhost' },
  failures: [],
  latency_ms: { llm: 0, tracker: 0, codehost: 0 },
}

/** Every call of the api object, each answering something harmless unless a test says otherwise. */
export function apiMock() {
  return {
    profile: vi.fn().mockResolvedValue(liveProfile),
    tickets: vi.fn().mockResolvedValue([]),
    trackerViews: vi.fn().mockResolvedValue(noViews),
    evictTickets: vi.fn().mockResolvedValue({ evicted: 0 }),
    targets: vi.fn().mockResolvedValue(sandboxOnly),
    startRun: vi.fn(),
    postSecret: vi.fn(),
    runs: vi.fn().mockResolvedValue([]),
    run: vi.fn(),
    runMetrics: vi.fn(),
    metrics: vi.fn(),
    runSync: vi.fn().mockResolvedValue(inSync),
    runTrace: vi.fn().mockResolvedValue({ entries: [] }),
    artifacts: vi.fn().mockResolvedValue({ run_id: 'run-2-aaaaaaaa', artifacts: [] }),
    artifact: vi.fn(),
    reapplyStatus: vi.fn().mockResolvedValue(inSync),
    act: vi.fn(),
    rate: vi.fn().mockResolvedValue(idleRate),
    devConfig: vi.fn().mockResolvedValue(mockDevConfig),
    injectFailure: vi.fn().mockResolvedValue({ failures: [] }),
    clearFailures: vi.fn().mockResolvedValue({ failures: [] }),
    setLatency: vi.fn().mockResolvedValue({ latency_ms: {} }),
    resetLatency: vi.fn().mockResolvedValue({ latency_ms: {} }),
    setTokenWindow: vi.fn().mockResolvedValue({ tpm_limit: 0 }),
    resetData: vi.fn().mockResolvedValue({ status: 'reset' }),
  }
}

/** Puts the harmless answers back after a test called `vi.resetAllMocks()`. */
export function restoreDefaults(api: ReturnType<typeof apiMock>) {
  api.profile.mockResolvedValue(liveProfile)
  api.targets.mockResolvedValue(sandboxOnly)
  api.trackerViews.mockResolvedValue(noViews)
  api.evictTickets.mockResolvedValue({ evicted: 0 })
  api.runs.mockResolvedValue([])
  api.runSync.mockResolvedValue(inSync)
  api.runTrace.mockResolvedValue({ entries: [] })
  api.artifacts.mockResolvedValue({ run_id: 'run-2-aaaaaaaa', artifacts: [] })
  api.reapplyStatus.mockResolvedValue(inSync)
  api.rate.mockResolvedValue(idleRate)
  api.devConfig.mockResolvedValue(mockDevConfig)
}
