import { describe, expect, it } from 'vite-plus/test'
import type { RunState, RunSummary, TicketSummary } from '@/lib/types'
import { buildBoard, COLUMN_OF_STATE, waitingCount, type BoardColumn } from './board'

// The design's table (docs/system-design/ops-ui.md, "Which run state is in which column"), typed out state by state.
const DESIGN: Record<RunState, Exclude<BoardColumn, 'ready'>> = {
  RUNNING: 'running',
  UNKNOWN: 'running',
  AWAITING_ANSWER: 'waiting',
  AWAITING_DECISIONS: 'waiting',
  AWAITING_INVESTIGATION_APPROVAL: 'waiting',
  AWAITING_SPEC_APPROVAL: 'waiting',
  AWAITING_PLAN_APPROVAL: 'waiting',
  BUDGET_EXCEEDED: 'waiting',
  FAILED: 'waiting',
  PAUSED: 'waiting',
  AWAITING_MR_REVIEW: 'review',
  COMPLETED: 'done',
  CANCELLED: 'done',
}

const NOW = Date.parse('2026-10-20T12:00:00Z')
const hoursAgo = (h: number) => new Date(NOW - h * 3_600_000).toISOString()

const ticket = (id: string): TicketSummary => ({
  id,
  key: id,
  title: `Title of ${id}`,
  url: null,
  status: 'ready',
  labels: [],
})

function run(id: string, state: RunState, over: Partial<RunSummary> = {}): RunSummary {
  return {
    run_id: `run-${id}-${state}`,
    ticket_id: id,
    ticket_key: id,
    title: `Title of ${id}`,
    state,
    current_step: null,
    spent_tokens: 1000,
    total_tokens: 100_000,
    cost_usd: 0.1,
    started_at: hoursAgo(5),
    updated_at: hoursAgo(5),
    step_started_at: null,
    ...over,
  }
}

describe('the column of every run state', () => {
  it.each(Object.entries(DESIGN))('%s is in %s', (state, column) => {
    expect(COLUMN_OF_STATE[state as RunState]).toBe(column)
  })

  it('names exactly the states the design names, none more', () => {
    expect(Object.keys(COLUMN_OF_STATE).sort()).toEqual(Object.keys(DESIGN).sort())
  })

  it.each(Object.entries(DESIGN))('a %s run shows as one card in %s', (state, column) => {
    const board = buildBoard([], [run('HOOK-1', state as RunState)], NOW)
    expect(board[column].map((c) => c.key)).toEqual(['HOOK-1'])
  })
})

describe('buildBoard', () => {
  it('puts an issue with no open run in Ready and shows an issue with open runs once', () => {
    const board = buildBoard([ticket('HOOK-1'), ticket('HOOK-2')], [run('HOOK-2', 'RUNNING')], NOW)
    expect(board.ready.map((c) => c.key)).toEqual(['HOOK-1'])
    expect(board.running.map((c) => c.key)).toEqual(['HOOK-2'])
  })

  it('counts the time in column from step_started_at, not from the start of the run', () => {
    const board = buildBoard(
      [],
      [run('HOOK-1', 'AWAITING_PLAN_APPROVAL', { step_started_at: hoursAgo(1) })],
      NOW,
    )
    expect(board.waiting[0].since).toBe(hoursAgo(1))
  })

  it('keeps ended runs of the window and leaves out older ones, with an ended issue also in Ready', () => {
    const runs = [
      run('HOOK-1', 'COMPLETED', { updated_at: hoursAgo(2) }),
      run('HOOK-2', 'CANCELLED', { updated_at: hoursAgo(24 * 3) }),
      run('HOOK-3', 'COMPLETED', { updated_at: hoursAgo(24 * 10) }),
    ]
    const tickets = [ticket('HOOK-1')]

    expect(buildBoard(tickets, runs, NOW, '24h').done.map((c) => c.key)).toEqual(['HOOK-1'])
    expect(buildBoard(tickets, runs, NOW).done.map((c) => c.key)).toEqual(['HOOK-1', 'HOOK-2'])
    const wide = buildBoard(tickets, runs, NOW, '30d')
    expect(wide.done.map((c) => c.key)).toEqual(['HOOK-1', 'HOOK-2', 'HOOK-3'])
    expect(wide.ready.map((c) => c.key)).toEqual(['HOOK-1'])
  })
})

describe('waitingCount', () => {
  it('counts the issues whose newest open run waits on a person', () => {
    expect(
      waitingCount([
        run('HOOK-1', 'PAUSED'),
        run('HOOK-2', 'RUNNING'),
        run('HOOK-3', 'COMPLETED'),
        run('HOOK-4', 'FAILED'),
      ]),
    ).toBe(2)
  })
})
