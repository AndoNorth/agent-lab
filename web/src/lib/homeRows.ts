import { isTerminal } from '@/lib/queries'
import type { RunState, RunSummary, TicketSummary } from '@/lib/types'

/** A run is open while it is going, waiting, paused or failed: only a completed or cancelled run is history. */
export function isOpenRun(run: RunSummary): boolean {
  return !isTerminal(run.state)
}

export type HomeRow =
  | { kind: 'ready'; ticket: TicketSummary }
  | { kind: 'run'; run: RunSummary; ticket: TicketSummary | null }

function newest(a: RunSummary, b: RunSummary): RunSummary {
  return (b.updated_at ?? b.started_at ?? '') > (a.updated_at ?? a.started_at ?? '') ? b : a
}

/**
 * One row per ticket: the ready tickets, then every ticket with an open run, so a ticket is never shown twice and
 * a ticket with an open run is never offered for a new one. The newest open run speaks for its ticket.
 */
export function buildHomeRows(tickets: TicketSummary[], runs: RunSummary[]): HomeRow[] {
  const open = new Map<string, RunSummary>()
  for (const run of runs.filter(isOpenRun)) {
    const seen = open.get(run.ticket_id)
    open.set(run.ticket_id, seen ? newest(seen, run) : run)
  }
  const byId = new Map(tickets.map((t) => [t.id, t]))
  const ready = tickets
    .filter((t) => !open.has(t.id))
    .map((ticket): HomeRow => ({ kind: 'ready', ticket }))
  const running = [...open.values()].map((run): HomeRow => ({
    kind: 'run',
    run,
    ticket: byId.get(run.ticket_id) ?? null,
  }))
  return [...running, ...ready]
}

/** The gate a run waits at, in the words of the home page. */
export function waitingOn(state: RunState): string | null {
  switch (state) {
    case 'AWAITING_ANSWER':
      return 'Answer'
    case 'AWAITING_DECISIONS':
      return 'Decisions'
    case 'AWAITING_SPEC_APPROVAL':
      return 'Spec approval'
    case 'AWAITING_INVESTIGATION_APPROVAL':
      return 'Investigation approval'
    case 'AWAITING_PLAN_APPROVAL':
      return 'Plan approval'
    case 'AWAITING_MR_REVIEW':
      return 'MR review'
    default:
      return null
  }
}
