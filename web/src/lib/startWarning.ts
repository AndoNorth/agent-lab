import type { RunSummary } from '@/lib/types'

/** Runs that ended for a ticket still offered for a new one, newest first: the page warns before a second start. */
export function runsByTicket(runs: RunSummary[]): Map<string, RunSummary[]> {
  const byTicket = new Map<string, RunSummary[]>()
  for (const run of runs) byTicket.set(run.ticket_id, [...(byTicket.get(run.ticket_id) ?? []), run])
  for (const list of byTicket.values())
    list.sort((a, b) => (b.updated_at ?? '').localeCompare(a.updated_at ?? ''))
  return byTicket
}

export interface StartWarningFacts {
  cacheOnly: boolean
  runs: RunSummary[]
}

/** What to say before a start: the ticket may come from the cache, or it already has runs. Null when there is nothing to say. */
export function startWarningFor(
  ticket: { id: string; stale?: boolean },
  earlier: Map<string, RunSummary[]>,
): StartWarningFacts | null {
  return ticket.stale || earlier.has(ticket.id)
    ? { cacheOnly: ticket.stale === true, runs: earlier.get(ticket.id) ?? [] }
    : null
}
