import { useState } from 'react'
import { Link } from 'react-router-dom'
import { StateBadge } from '@/components/StateBadge'
import { Card } from '@/components/ui/card'
import { errorMessage } from '@/lib/api'
import { formatStarted } from '@/lib/format'
import { useRuns } from '@/lib/queries'
import { countByFilter, matchesFilter, RUN_FILTERS, type RunFilter } from '@/lib/runFilter'
import { STEP_LABELS } from '@/lib/steps'
import type { RunSummary } from '@/lib/types'
import { cn } from '@/lib/utils'

function spend(run: RunSummary): string {
  if (run.spent_tokens === null || run.total_tokens === null) return 'unknown'
  return `${run.spent_tokens.toLocaleString('en-US')} of ${run.total_tokens.toLocaleString('en-US')} tokens`
}

function RunRow({ run }: { run: RunSummary }) {
  const step = run.current_step ? `At ${STEP_LABELS[run.current_step]}` : null
  return (
    <li>
      <Link
        to={`/runs/${run.run_id}`}
        className="flex flex-col gap-1.5 px-4 py-3 hover:bg-muted focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring md:grid md:grid-cols-[minmax(0,1fr)_200px_210px_110px] md:items-center md:gap-x-4"
      >
        <span className="min-w-0">
          {run.title ? (
            <>
              <span className="font-semibold">{run.ticket_key}</span>
              <span className="ml-2">{run.title}</span>
            </>
          ) : (
            // A run that never read its ticket (it failed first, or the worker is offline) knows only the ticket id.
            <span className="font-semibold">Ticket {run.ticket_key}</span>
          )}
          <span className="block truncate text-[11px] text-muted-foreground">{run.run_id}</span>
        </span>
        <span className="self-start md:self-auto">
          <StateBadge state={run.state} />
        </span>
        <span className="text-[11px] text-muted-foreground">
          {step ? (
            <span className="md:block">
              {step}
              <span className="md:hidden"> · </span>
            </span>
          ) : null}
          <span className="md:block">{spend(run)}</span>
          <span className="md:hidden">
            {' · '}
            <span className="whitespace-nowrap">{formatStarted(run.started_at)}</span>
          </span>
        </span>
        <span className="hidden text-right text-[11px] text-muted-foreground md:block">
          {formatStarted(run.started_at)}
        </span>
      </Link>
    </li>
  )
}

export function RunListPage() {
  const runs = useRuns()
  const [filter, setFilter] = useState<RunFilter>('all')
  const all = runs.data ?? []
  const counts = countByFilter(all)
  const shown = all.filter((run) => matchesFilter(run, filter))
  // Offline only shows up while the worker is down, so a healthy list is not cluttered by a chip that is always zero.
  const chips = RUN_FILTERS.filter(
    (f) => f.key !== 'offline' || counts.offline > 0 || filter === f.key,
  )

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-[15px] font-bold">Runs</h1>
        <div role="group" aria-label="Filter by state" className="flex flex-wrap gap-1.5">
          {chips.map((chip) => (
            <button
              key={chip.key}
              type="button"
              aria-pressed={filter === chip.key}
              onClick={() => setFilter(chip.key)}
              className={cn(
                'h-7 rounded-md border px-2.5 text-[11px] font-semibold uppercase tracking-[0.04em] transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring',
                filter === chip.key
                  ? 'border-primary bg-muted text-primary'
                  : 'border-border bg-card text-foreground hover:bg-muted',
              )}
            >
              {chip.label} <span className="ml-1.5 text-muted-foreground">{counts[chip.key]}</span>
            </button>
          ))}
        </div>
      </div>

      {runs.isPending ? <p className="text-muted-foreground">Loading runs...</p> : null}
      {runs.isError ? (
        <p role="alert" className="text-s-fail">
          Could not load the runs: {errorMessage(runs.error)}
        </p>
      ) : null}
      {runs.isSuccess && all.length === 0 ? (
        <p className="text-muted-foreground">
          No runs yet.{' '}
          <Link to="/" className="text-primary underline">
            Start one from a ticket
          </Link>
          .
        </p>
      ) : null}
      {runs.isSuccess && all.length > 0 && shown.length === 0 ? (
        <p className="text-muted-foreground">No runs in this state.</p>
      ) : null}
      {shown.length > 0 ? (
        <Card>
          <ul aria-label="Runs" className="divide-y divide-border">
            {shown.map((run) => (
              <RunRow key={run.run_id} run={run} />
            ))}
          </ul>
        </Card>
      ) : null}
      {runs.isSuccess ? (
        <p className="text-[11px] text-muted-foreground">
          The 50 most recent runs, and every run that is still open.
        </p>
      ) : null}
    </div>
  )
}
