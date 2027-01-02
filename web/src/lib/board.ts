import { buildHomeRows, isOpenRun } from '@/lib/homeRows'
import type { RunState, RunSummary, TicketSummary } from '@/lib/types'

export type BoardColumn = 'ready' | 'running' | 'waiting' | 'review' | 'done'

export const BOARD_COLUMNS: { key: BoardColumn; label: string }[] = [
  { key: 'ready', label: 'Ready' },
  { key: 'running', label: 'Running' },
  { key: 'waiting', label: 'Waiting on you' },
  { key: 'review', label: 'Review' },
  { key: 'done', label: 'Done' },
]

/**
 * The column of every run state, from the design's table (docs/system-design/ops-ui.md). A paused, failed or
 * budget-stopped run is in Waiting on you because each waits for a person's Resume, Restart or Extend. Typed as a
 * Record so a new RunState does not compile until it has a column.
 */
export const COLUMN_OF_STATE: Record<RunState, Exclude<BoardColumn, 'ready'>> = {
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

export type DoneWindow = '24h' | '7d' | '30d'

export const DONE_WINDOWS: { key: DoneWindow; label: string; ms: number }[] = [
  { key: '24h', label: '24 hours', ms: 24 * 3_600_000 },
  { key: '7d', label: '7 days', ms: 7 * 24 * 3_600_000 },
  { key: '30d', label: '30 days', ms: 30 * 24 * 3_600_000 },
]

export const DEFAULT_DONE_WINDOW: DoneWindow = '7d'

export interface BoardCard {
  /** A run's id, or `ticket:<id>` for an issue with no open run. */
  id: string
  column: BoardColumn
  key: string
  title: string
  run: RunSummary | null
  /** When the card entered its state, for the time in column. Null on a Ready card, which no run has started. */
  since: string | null
}

/**
 * The time in column counts from the current step's start. `updated_at` is the start time of an open run, so it
 * stands in only when the step is unknown, and it is the end time of an ended run.
 */
function sinceOf(run: RunSummary): string | null {
  return isOpenRun(run)
    ? (run.step_started_at ?? run.updated_at)
    : (run.updated_at ?? run.started_at)
}

function runCard(run: RunSummary, ticket: TicketSummary | null): BoardCard {
  return {
    id: run.run_id,
    column: COLUMN_OF_STATE[run.state],
    key: run.title ? run.ticket_key : (ticket?.key ?? run.ticket_key),
    title: run.title || (ticket?.title ?? ''),
    run,
    since: sinceOf(run),
  }
}

/**
 * The five columns. An issue with open runs is one card, as `buildHomeRows` decides, and an ended run is a card
 * of its own in Done while it is newer than the window, so an issue can be in Ready and in Done at once.
 */
export function buildBoard(
  tickets: TicketSummary[],
  runs: RunSummary[],
  now: number,
  window: DoneWindow = DEFAULT_DONE_WINDOW,
): Record<BoardColumn, BoardCard[]> {
  const columns: Record<BoardColumn, BoardCard[]> = {
    ready: [],
    running: [],
    waiting: [],
    review: [],
    done: [],
  }
  for (const row of buildHomeRows(tickets, runs)) {
    if (row.kind === 'ready') {
      columns.ready.push({
        id: `ticket:${row.ticket.id}`,
        column: 'ready',
        key: row.ticket.key,
        title: row.ticket.title,
        run: null,
        since: null,
      })
    } else {
      const card = runCard(row.run, row.ticket)
      columns[card.column].push(card)
    }
  }
  const byId = new Map(tickets.map((t) => [t.id, t]))
  const span = DONE_WINDOWS.find((w) => w.key === window)!.ms
  for (const run of runs) {
    if (isOpenRun(run)) continue
    const ended = Date.parse(run.updated_at ?? run.started_at ?? '')
    if (Number.isNaN(ended) || now - ended > span) continue
    columns.done.push(runCard(run, byId.get(run.ticket_id) ?? null))
  }
  // The longest waiting first, so the top of a column is what has waited most; Done shows the newest first.
  const since = (c: BoardCard) => Date.parse(c.since ?? '') || 0
  for (const key of ['running', 'waiting', 'review'] as const) {
    columns[key].sort((a, b) => since(a) - since(b))
  }
  columns.done.sort((a, b) => since(b) - since(a))
  return columns
}

/** How many runs wait on a person, for the header. It follows the board's rule: the newest open run speaks for an issue. */
export function waitingCount(runs: RunSummary[]): number {
  return buildHomeRows([], runs).filter(
    (row) => row.kind === 'run' && COLUMN_OF_STATE[row.run.state] === 'waiting',
  ).length
}
