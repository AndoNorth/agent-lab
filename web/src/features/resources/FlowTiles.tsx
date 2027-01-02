import type { UseQueryResult } from '@tanstack/react-query'
import { errorMessage } from '@/lib/api'
import { percent } from '@/lib/metricsView'
import type { MetricsFlow } from '@/lib/types'
import { Tile } from './Tile'

/** What a tile says when its group has not answered: a missing answer is neither a gap in the data nor a zero. */
function unanswered(flow: UseQueryResult<MetricsFlow, unknown>): string | null {
  if (flow.isError) return `Could not load: ${errorMessage(flow.error)}`
  return flow.isPending ? 'Loading' : null
}

/**
 * Runs in flight, split as the board's columns are: a run the engine cannot place (UNKNOWN) is in Running there, so
 * it counts as running here and the split adds up to the total.
 */
export function InFlightTile({ flow }: { flow: UseQueryResult<MetricsFlow, unknown> }) {
  const split = flow.data?.runs_in_flight
  const total = split?.total
  const running =
    split && split.running.value !== null && split.unknown.value !== null
      ? split.running.value + split.unknown.value
      : null
  return (
    <Tile
      label="Runs in flight"
      value={total?.value == null ? null : String(total.value)}
      detail={
        split
          ? `${running ?? '?'} running, ${split.waiting_on_you.value ?? '?'} waiting on you, ${split.in_review.value ?? '?'} in review`
          : null
      }
      note={unanswered(flow) ?? (total?.partial ? 'The live runs could not be read' : null)}
    />
  )
}

export function FirstPassTile({
  flow,
  label,
}: {
  flow: UseQueryResult<MetricsFlow, unknown>
  label: string
}) {
  const pass = flow.data?.first_pass_success
  return (
    <Tile
      label={label}
      value={percent(pass)}
      note={
        unanswered(flow) ??
        (pass?.value === null
          ? 'No run has ended in the window'
          : pass?.partial
            ? 'Partly measured: a retry that succeeded is not counted'
            : null)
      }
    />
  )
}
