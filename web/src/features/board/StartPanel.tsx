import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Button } from '@/components/ui/button'
import { busyRunId, errorMessage, startRefusal } from '@/lib/api'
import { useStartRun, useTargets } from '@/lib/queries'
import { PRESETS, type Preset, type RunSummary, type TicketSummary } from '@/lib/types'
import { EarlierMarks, StartWarning } from '@/features/start/marks'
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
  // As on the Start page: with more than one repo the default one is sent, with its working directory, and a
  // read-only one is refused. Without a target the run would go to the stack's own project, with no pinned commit.
  const targets = useTargets().data
  const target =
    targets && targets.targets.length > 1
      ? (targets.targets.find((t) => t.id === targets.default) ?? null)
      : null
  const readOnly = target !== null && !target.write

  return (
    <div className="flex flex-col gap-3">
      <p>
        <span className="font-semibold">{ticket.key}</span>{' '}
        <span className="ml-2">{ticket.title}</span>
      </p>
      <p className="flex flex-wrap gap-2 empty:hidden">
        <EarlierMarks ticket={ticket} earlier={earlier} />
      </p>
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
      {readOnly ? (
        <p role="status" className="text-[11px] text-muted-foreground">
          The default repo is read only, so a run cannot start on it. Choose another repo on the
          Start page.
        </p>
      ) : null}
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
          disabled={preset === null || start.isPending || readOnly}
          onClick={() =>
            preset &&
            start.mutate(
              {
                ticketId: ticket.id,
                preset,
                ...(target ? { target: target.id, workdir: '.' } : {}),
              },
              { onSuccess: onStarted },
            )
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
