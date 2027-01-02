import { describe, expect, it } from 'vite-plus/test'
import type { RunState, RunSummary, TicketSummary } from '@/lib/types'
import { buildHomeRows, isOpenRun, waitingOn } from './homeRows'

const ticket = (id: string): TicketSummary => ({
  id,
  key: `#${id}`,
  title: `Ticket ${id}`,
  url: null,
  status: 'ready',
  labels: [],
})

function run(id: string, state: RunState, updated = '2026-10-16T12:00:00Z'): RunSummary {
  return {
    run_id: `run-${id}-${state}`,
    ticket_id: id,
    ticket_key: `#${id}`,
    title: `Ticket ${id}`,
    state,
    current_step: null,
    spent_tokens: 0,
    total_tokens: 100,
    cost_usd: 0,
    started_at: updated,
    updated_at: updated,
    step_started_at: null,
  }
}

describe('buildHomeRows', () => {
  it('counts every state but completed and cancelled as open', () => {
    expect(isOpenRun(run('1', 'FAILED'))).toBe(true)
    expect(isOpenRun(run('1', 'BUDGET_EXCEEDED'))).toBe(true)
    expect(isOpenRun(run('1', 'COMPLETED'))).toBe(false)
    expect(isOpenRun(run('1', 'CANCELLED'))).toBe(false)
  })

  it('lists open runs, then ready tickets, one row per ticket', () => {
    const rows = buildHomeRows(
      [ticket('1'), ticket('2')],
      [run('2', 'RUNNING'), run('3', 'FAILED'), run('1', 'COMPLETED')],
    )

    expect(
      rows.map((r) => (r.kind === 'run' ? `run:${r.run.ticket_id}` : `ready:${r.ticket.id}`)),
    ).toEqual(['run:2', 'run:3', 'ready:1'])
  })

  it('lets the newest open run speak for its ticket', () => {
    const rows = buildHomeRows(
      [],
      [run('1', 'FAILED', '2026-10-16T10:00:00Z'), run('1', 'PAUSED', '2026-10-16T11:00:00Z')],
    )

    expect(rows).toHaveLength(1)
    expect(rows[0]).toMatchObject({ kind: 'run', run: { state: 'PAUSED' } })
  })

  it('names the gate a run waits at', () => {
    expect(waitingOn('AWAITING_ANSWER')).toBe('Answer')
    expect(waitingOn('AWAITING_PLAN_APPROVAL')).toBe('Plan approval')
    expect(waitingOn('AWAITING_MR_REVIEW')).toBe('MR review')
    expect(waitingOn('RUNNING')).toBeNull()
  })
})
