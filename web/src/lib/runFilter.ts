import type { RunState, RunSummary } from '@/lib/types'

export type RunFilter =
  | 'all'
  | 'needs-you'
  | 'running'
  | 'paused'
  | 'completed'
  | 'failed'
  | 'cancelled'
  | 'offline'

/** The filter chips of the run list, in order. Each one is a group of states a person thinks of as one thing. */
export const RUN_FILTERS: { key: RunFilter; label: string; states: RunState[] | null }[] = [
  { key: 'all', label: 'All', states: null },
  {
    key: 'needs-you',
    label: 'Needs you',
    states: [
      'AWAITING_ANSWER',
      'AWAITING_INVESTIGATION_APPROVAL',
      'AWAITING_DECISIONS',
      'AWAITING_SPEC_APPROVAL',
      'AWAITING_PLAN_APPROVAL',
      'AWAITING_MR_REVIEW',
      'BUDGET_EXCEEDED',
    ],
  },
  { key: 'running', label: 'Running', states: ['RUNNING'] },
  { key: 'paused', label: 'Paused', states: ['PAUSED'] },
  { key: 'completed', label: 'Completed', states: ['COMPLETED'] },
  { key: 'failed', label: 'Failed', states: ['FAILED'] },
  { key: 'cancelled', label: 'Cancelled', states: ['CANCELLED'] },
  { key: 'offline', label: 'Offline', states: ['UNKNOWN'] },
]

export function matchesFilter(run: RunSummary, filter: RunFilter): boolean {
  const states = RUN_FILTERS.find((f) => f.key === filter)?.states
  return !states || states.includes(run.state)
}

export function countByFilter(runs: RunSummary[]): Record<RunFilter, number> {
  return Object.fromEntries(
    RUN_FILTERS.map((f) => [f.key, runs.filter((run) => matchesFilter(run, f.key)).length]),
  ) as Record<RunFilter, number>
}
