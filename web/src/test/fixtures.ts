import type { RunView, StepRow } from '@/lib/types'

export function stepRow(overrides: Partial<StepRow> = {}): StepRow {
  return {
    step: 'fetch_ticket',
    iteration: 1,
    status: 'done',
    attempts: 1,
    started_at: '2026-10-10T12:00:00Z',
    duration_ms: 2100,
    tokens: 0,
    cost_usd: 0,
    last_error: null,
    ...overrides,
  }
}

export function runView(overrides: Partial<RunView> = {}): RunView {
  return {
    run_id: 'run-HOOK-102-aaaaaaaa',
    state: 'COMPLETED',
    budget: {
      preset: '50k',
      total_tokens: 50_000,
      spent_tokens: 5_500,
      cost_usd: 0.0305,
      phases: { plan: { allowance: 10_000, spent: 1_500 }, implement: { allowance: 40_000, spent: 4_000 } },
    },
    ticket: { key: 'HOOK-102', summary: 'Sign webhook payloads with HMAC-SHA256', type: 'Story', priority: 'Medium' },
    current_step: null,
    pause_requested: false,
    pause: null,
    steps: [
      stepRow({ step: 'fetch_ticket' }),
      stepRow({ step: 'plan', duration_ms: 1000, tokens: 1_500 }),
      stepRow({ step: 'implement', duration_ms: 1000, tokens: 4_000 }),
      stepRow({ step: 'open_mr', duration_ms: 1000 }),
      stepRow({ step: 'comment', duration_ms: 1000 }),
    ],
    gate: null,
    retry: null,
    result: { mr_url: 'http://gitlab.mock/acme/app/-/merge_requests/1', comment_id: 'stub-1' },
    error: null,
    rate: null,
    degraded: false,
    ...overrides,
  }
}
