import { Link } from 'react-router-dom'
import { percent } from '@/lib/metricsView'
import { useMetrics } from '@/lib/queries'
import { FirstPassTile, InFlightTile } from './FlowTiles'
import { Tile } from './Tile'

const WINDOW = '24h'
const NOT_REPORTED = 'The host has not reported'

/** The four tiles across the top of the board; each is a link to the full view at /resources. */
export function FlowStrip() {
  const flow = useMetrics('flow', WINDOW)
  const resources = useMetrics('resources', WINDOW)
  const data = resources.data
  const offline = data?.sampler === 'offline'
  const loading = resources.isPending ? 'Loading' : null
  const claude = data?.claude_share

  return (
    <nav aria-label="Flow strip" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
      <Link to="/resources" aria-label="Runs in flight" className="block h-full">
        <InFlightTile flow={flow} />
      </Link>
      <Link to="/resources" aria-label="First-pass success" className="block h-full">
        <FirstPassTile flow={flow} label={`First-pass success, ${WINDOW}`} />
      </Link>
      <Link to="/resources" aria-label="Factory CPU and memory share" className="block h-full">
        <Tile
          label="Factory CPU and memory"
          value={
            data && !offline
              ? `${percent(data.factory.cpu_share) ?? 'no data'} CPU, ${percent(data.factory.memory_share) ?? 'no data'} memory`
              : null
          }
          note={
            offline
              ? NOT_REPORTED
              : (loading ??
                (data?.factory.cpu_share.partial
                  ? 'Partly measured: some of the window has no reading'
                  : null))
          }
        />
      </Link>
      <Link to="/resources" aria-label="Claude share" className="block h-full">
        {/* A partial share has an unread other side, so it would read near 100%: the factory's tokens stand alone. */}
        <Tile
          label="Claude share"
          value={
            !data || offline || !claude
              ? null
              : claude.partial
                ? `${claude.factory_tokens.toLocaleString('en-US')} tokens`
                : percent(claude)
          }
          note={
            offline
              ? NOT_REPORTED
              : (loading ??
                (claude?.partial
                  ? "The share is not measured: the factory's Claude usage alone"
                  : null))
          }
        />
      </Link>
    </nav>
  )
}
