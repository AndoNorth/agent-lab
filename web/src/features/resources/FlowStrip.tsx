import { Link } from 'react-router-dom'
import { percent } from '@/lib/metricsView'
import { useMetrics } from '@/lib/queries'
import { Tile } from './Tile'

const WINDOW = '24h'
const NOT_REPORTED = 'The host has not reported'

/** The four tiles across the top of the board; each is a link to the full view at /resources. */
export function FlowStrip() {
  const summary = useMetrics('summary', WINDOW)
  const flow = useMetrics('flow', WINDOW)
  const resources = useMetrics('resources', WINDOW)
  const offline = resources.data?.sampler === 'offline'
  const split = flow.data?.runs_in_flight
  const total = summary.data?.flow.runs_in_flight
  const pass = summary.data?.flow.first_pass_success

  const shared = (value: string | null) => (offline ? null : value)
  const shareNote = (partial: boolean | undefined) =>
    offline ? NOT_REPORTED : partial ? 'Partly measured: some of the window has no reading' : null

  return (
    <nav aria-label="Flow strip" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
      <Link to="/resources" aria-label="Runs in flight" className="block">
        <Tile
          label="Runs in flight"
          value={total?.value === null || total === undefined ? null : String(total.value)}
          detail={
            split
              ? `${split.running.value ?? '?'} running, ${split.waiting_on_you.value ?? '?'} waiting on you, ${split.in_review.value ?? '?'} in review`
              : null
          }
          note={total?.partial ? 'The live runs could not be read' : null}
        />
      </Link>
      <Link to="/resources" aria-label="First-pass success" className="block">
        <Tile
          label={`First-pass success, ${WINDOW}`}
          value={percent(pass)}
          note={
            pass?.value === null || pass === undefined
              ? 'No run has ended in the window'
              : pass.partial
                ? 'Partly measured: a retry that succeeded is not counted'
                : null
          }
        />
      </Link>
      <Link to="/resources" aria-label="Factory CPU and memory share" className="block">
        <Tile
          label="Factory CPU and memory"
          value={shared(
            resources.data
              ? `${percent(resources.data.factory.cpu_share) ?? 'no data'} CPU, ${percent(resources.data.factory.memory_share) ?? 'no data'} memory`
              : null,
          )}
          note={
            resources.data
              ? shareNote(resources.data.factory.cpu_share.partial)
              : resources.isPending
                ? 'Loading'
                : null
          }
        />
      </Link>
      <Link to="/resources" aria-label="Claude share" className="block">
        <Tile
          label="Claude share"
          value={shared(percent(resources.data?.claude_share))}
          note={
            resources.data
              ? shareNote(resources.data.claude_share.partial)
              : resources.isPending
                ? 'Loading'
                : null
          }
        />
      </Link>
    </nav>
  )
}
