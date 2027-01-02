import { describe, expect, it } from 'vite-plus/test'
import { countByFilter, matchesFilter, RUN_FILTERS } from './runFilter'
import type { RunState, RunSummary } from './types'

const STATES: RunState[] = [
  'RUNNING',
  'AWAITING_ANSWER',
  'AWAITING_PLAN_APPROVAL',
  'AWAITING_MR_REVIEW',
  'PAUSED',
  'BUDGET_EXCEEDED',
  'FAILED',
  'CANCELLED',
  'COMPLETED',
  'UNKNOWN',
]

function run(state: RunState): RunSummary {
  return {
    run_id: `run-${state}`,
    ticket_id: '1',
    ticket_key: '#1',
    title: '',
    state,
    current_step: null,
    spent_tokens: 0,
    total_tokens: 0,
    cost_usd: 0,
    started_at: null,
    updated_at: null,
    step_started_at: null,
  }
}

describe('run filters', () => {
  it('puts every state in exactly one group besides All', () => {
    for (const state of STATES) {
      const groups = RUN_FILTERS.filter((f) => f.key !== 'all' && matchesFilter(run(state), f.key))
      expect(groups, state).toHaveLength(1)
    }
  })

  it('All matches everything', () => {
    expect(STATES.every((state) => matchesFilter(run(state), 'all'))).toBe(true)
  })

  it('counts a group', () => {
    const counts = countByFilter(STATES.map(run))

    expect(counts.all).toBe(10)
    expect(counts['needs-you']).toBe(4)
    expect(counts.offline).toBe(1)
  })
})
