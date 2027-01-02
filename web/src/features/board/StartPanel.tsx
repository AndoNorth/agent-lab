import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Button } from '@/components/ui/button'
import { busyRunId, errorMessage, startRefusal } from '@/lib/api'
import { useStartRun } from '@/lib/queries'
import { PRESETS, type Preset, type RunSummary, type TicketSummary } from '@/lib/types'
import { Mark, StartWarning } from '@/features/start/marks'
import { startWarningFor } from '@/lib/startWarning'

/**
 * The budget and nothing else. The preset has no default, as on the Start page, so a start is never one click;
 * the Start page stays the one place for the target, model, pipeline and Claude access.
 */
export function StartPanel({
  ticket,
  earlier,
  onStarted,
}: {
  ticket: TicketSummary
  earlier: Map<string, RunSummary[]>
  onStarted: () => void
}) {
  const start = useStartRun()
  const [preset, setPreset] = useState<Preset | null>(null)
  const warning = startWarningFor(ticket, earlier)
  const busy = busyRunId(start.error)

  return (
    <div className="flex flex-col gap-3">
      <p>
        <span className="font-semibold">{ticket.key}</span>{' '}
        <span className="ml-2">{ticket.title}</span>
      </p>
      {ticket.stale || earlier.has(ticket.id) ? (
        <p className="flex flex-wrap gap-2">
          {ticket.stale ? (
            <Mark title="Not confirmed by the tracker: the last answer it gave">cache only</Mark>
          ) : null}
          {earlier.has(ticket.id) ? (
            <Mark title="This ticket has a finished run">run before</Mark>
          ) : null}
        </p>
      ) : null}
      <fieldset aria-label="Budget preset" className="flex flex-col gap-1.5">
        {(Object.keys(PRESETS) as Preset[]).map((key) => (
          <label
            key={key}
            className="flex cursor-pointer items-center gap-2 rounded-md border border-border px-3 py-2 hover:bg-muted has-[:checked]:border-primary has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring"
          >
            <input
              type="radio"
              name="board-preset"
              value={key}
              checked={preset === key}
              disabled={start.isPending}
              onChange={() => {
                setPreset(key)
                start.reset()
              }}
              className="accent-primary"
            />
            {key} tokens
          </label>
        ))}
      </fieldset>
      {preset ? (
        <p className="text-[11px] text-muted-foreground">
          Total {PRESETS[preset].total.toLocaleString('en-US')} · Plan{' '}
          {PRESETS[preset].plan.toLocaleString('en-US')} · Implement{' '}
          {PRESETS[preset].implement.toLocaleString('en-US')}
        </p>
      ) : (
        <p className="text-[11px] text-muted-foreground">Choose a budget to enable Start.</p>
      )}
      {warning ? <StartWarning warning={warning} /> : null}
      {busy ? (
        <p role="alert" className="text-s-fail">
          This ticket already has a run in progress.{' '}
          <Link to={`/runs/${busy}`} className="underline">
            Open it
          </Link>
        </p>
      ) : start.isError ? (
        <p role="alert" className="text-s-fail">
          {startRefusal(start.error) ?? `Could not start the run: ${errorMessage(start.error)}`}
        </p>
      ) : null}
      <div className="flex flex-wrap items-center gap-3">
        <Button
          disabled={preset === null || start.isPending}
          onClick={() =>
            preset && start.mutate({ ticketId: ticket.id, preset }, { onSuccess: onStarted })
          }
        >
          {start.isPending ? 'Starting...' : 'Start run'}
        </Button>
        <Link to="/" className="text-[11px] underline">
          Other options on the Start page
        </Link>
      </div>
    </div>
  )
}
