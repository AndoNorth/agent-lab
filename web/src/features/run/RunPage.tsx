import { RefreshCw } from 'lucide-react'
import { useState } from 'react'
import { useEffect } from 'react'
import { Link, useLocation, useParams } from 'react-router-dom'
import { Meter } from '@/components/Meter'
import { StateBadge } from '@/components/StateBadge'
import { StepsAccordion, StepTimeline } from '@/components/StepTimeline'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { ApiError, errorMessage } from '@/lib/api'
import { canCancel } from '@/lib/actions'
import { useRun, useRunMetrics, useRunPeak } from '@/lib/queries'
import { formatDuration } from '@/lib/format'
import { runTimes, STEP_LABELS } from '@/lib/steps'
import type { RunView } from '@/lib/types'
import { useNarrow } from '@/lib/useNarrow'
import { ActionPanel } from './ActionPanel'
import { ArtifactsPanel } from './ArtifactsPanel'
import { BreakdownPanel } from './BreakdownPanel'
import { CancelRun } from './CancelRun'
import { CiPanel } from './CiPanel'
import { GuardrailPanel, PauseRun } from './GuardrailPanel'
import { ToolCalls } from './ToolCalls'
import { UsagePanel } from './UsagePanel'
import { TrackerStrip } from './TrackerStrip'

/** A run that never read its ticket (it is just starting, or failed on the first call) is named by its ticket id. */
function untitled(view: RunView): string {
  if (view.state === 'RUNNING') return 'Starting...'
  return `Ticket ${view.run_id.replace(/^run-/, '').replace(/-[^-]*$/, '')}`
}

/** Start > Runs > ticket: the way back to the home page and to the Runs list. */
function Breadcrumb({ current }: { current: string }) {
  return (
    <nav aria-label="Breadcrumb" className="text-[11px] text-muted-foreground">
      <ol className="flex flex-wrap items-center gap-1.5">
        <li>
          <Link to="/" className="underline hover:text-foreground">
            Start
          </Link>
        </li>
        <li aria-hidden="true">&gt;</li>
        <li>
          <Link to="/runs" className="underline hover:text-foreground">
            Runs
          </Link>
        </li>
        <li aria-hidden="true">&gt;</li>
        <li aria-current="page">{current}</li>
      </ol>
    </nav>
  )
}

export function RunPage() {
  const { id = '' } = useParams()
  const run = useRun(id)
  const narrow = useNarrow()
  // useRun keeps polling a 404, and TanStack Query drops the error of a query with no data while it refetches, so the
  // first 404 is latched: the page must not swap between the not-found alert and the loading line every poll.
  const [gone, setGone] = useState(false)
  if (!gone && run.error instanceof ApiError && run.error.status === 404) setGone(true)
  // A run whose workflow is gone answers 404 here, but an ended one is still in the metrics index.
  const metrics = useRunMetrics(id, gone && !run.data)
  const peak = useRunPeak(id, run.data?.state)

  // The board's Answer button opens the page at the question, which is not drawn until the run has loaded.
  const { hash } = useLocation()
  const loaded = run.data !== undefined
  useEffect(() => {
    if (hash === '#action' && loaded) document.getElementById('action')?.scrollIntoView()
  }, [hash, loaded])

  if (gone && !run.data) {
    if (metrics.isPending) return <p className="text-muted-foreground">Loading run...</p>
    return (
      <div className="flex flex-col gap-4">
        <Breadcrumb current={id} />
        {metrics.data ? (
          <>
            <h1 className="text-[15px] font-bold">{id}</h1>
            <p role="status" className="text-[11px] text-muted-foreground">
              This run has ended and its workflow is gone, so only its recorded steps are shown.
            </p>
            <BreakdownPanel source={metrics.data} />
          </>
        ) : (
          <p role="alert" className="rounded-lg border border-s-fail bg-s-fail/10 p-4 text-s-fail">
            Run {id} was not found.
          </p>
        )}
      </div>
    )
  }

  if (run.isPending) return <p className="text-muted-foreground">Loading run...</p>

  if (run.isError && !run.data) {
    return (
      <div className="flex flex-col gap-4">
        <Breadcrumb current={id} />
        <p role="alert" className="rounded-lg border border-s-fail bg-s-fail/10 p-4 text-s-fail">
          Could not load the run: {errorMessage(run.error)}
        </p>
      </div>
    )
  }

  const view = run.data
  const retrying = view.state === 'RUNNING' && view.retry !== null
  const times = runTimes(view.steps)
  const controls = (
    <>
      <PauseRun view={view} />
      {canCancel(view.state) ? <CancelRun runId={view.run_id} /> : null}
    </>
  )

  return (
    <div className="flex flex-col gap-6">
      <Breadcrumb current={view.ticket?.key ?? id} />
      {run.isError ? (
        <p
          role="status"
          className="rounded-lg border border-s-retry bg-s-retry/10 p-3 text-s-retry"
        >
          Could not refresh, showing the last known state.
        </p>
      ) : null}
      {view.degraded ? (
        <p role="status" className="rounded-lg border border-s-cancel bg-s-cancel/10 p-3">
          This run cannot be read while the worker is offline, so nothing can be done to it. It is
          safe, and its state shows again as soon as the worker is back.
        </p>
      ) : null}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="text-[15px] font-bold">
              {view.ticket?.url && /^https?:\/\//.test(view.ticket.url) ? (
                <a
                  href={view.ticket.url}
                  target="_blank"
                  rel="noreferrer"
                  className="hover:underline"
                >
                  {view.ticket.key}
                </a>
              ) : view.ticket ? (
                view.ticket.title ? (
                  view.ticket.key
                ) : (
                  `Ticket ${view.ticket.key}`
                )
              ) : (
                untitled(view)
              )}
            </h1>
            <StateBadge state={view.state} retrying={retrying} />
          </div>
          <p className="truncate" title={view.ticket?.title}>
            {view.ticket?.title}
          </p>
          <p className="text-[11px] text-muted-foreground">{view.run_id}</p>
          {times ? (
            <p className="flex flex-wrap gap-x-3 text-[11px] text-muted-foreground">
              <span>Agent worked {formatDuration(times.workingMs)}</span>
              <span>Waited on a person {formatDuration(times.waitingMs)}</span>
            </p>
          ) : null}
          {view.own_claude_token ? (
            <p className="text-[11px] text-muted-foreground">
              running on {view.owner ? `${view.owner}'s` : 'your'} Claude token
            </p>
          ) : view.owner ? (
            <p className="text-[11px] text-muted-foreground">for {view.owner}</p>
          ) : null}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {narrow ? null : controls}
          <Button variant="outline" onClick={() => run.refetch()} disabled={run.isFetching}>
            <RefreshCw size={12} aria-hidden="true" />
            Refresh
          </Button>
        </div>
      </div>

      <div
        className={
          view.degraded
            ? 'grid grid-cols-[minmax(0,1fr)] gap-6'
            : 'grid grid-cols-[minmax(0,1fr)] gap-6 md:grid-cols-[240px_minmax(0,1fr)]'
        }
      >
        {view.degraded || narrow ? null : (
          <Card className="h-fit">
            <CardHeader>
              <CardTitle>Steps</CardTitle>
            </CardHeader>
            <CardContent className="p-2">
              <StepTimeline
                steps={view.steps}
                current={view.current_step}
                budgetStopped={view.state === 'BUDGET_EXCEEDED'}
              />
            </CardContent>
          </Card>
        )}

        <div className="flex flex-col gap-6">
          <GuardrailPanel view={view} />
          {/* The board's Answer button links here (#action). */}
          <div id="action" className="empty:hidden">
            <ActionPanel key={`${view.state}-${view.steps.length}`} view={view} />
          </div>
          {narrow && !view.degraded ? (
            <StepsAccordion
              steps={view.steps}
              current={view.current_step}
              budgetStopped={view.state === 'BUDGET_EXCEEDED'}
            />
          ) : null}

          <BreakdownPanel source={view} peak={peak.data} />

          <UsagePanel view={view} />

          {view.steps
            .filter((row) => row.detail?.job_id)
            .map((row) => (
              <ToolCalls key={`${row.step}-${row.iteration}`} runId={view.run_id} row={row} />
            ))}

          {view.ticket ? <TrackerStrip view={view} /> : null}

          <CiPanel steps={view.steps} />

          <ArtifactsPanel view={view} />

          {view.error ? (
            <div
              role="alert"
              className="rounded-lg border border-s-fail bg-s-fail/10 p-4 text-s-fail"
            >
              <p className="font-semibold">The run failed at {STEP_LABELS[view.error.step]}.</p>
              <p className="break-words">{view.error.message}</p>
            </div>
          ) : null}

          {view.result && /^https?:\/\//.test(view.result.mr_url) ? (
            <Card>
              <CardHeader>
                <CardTitle>Result</CardTitle>
              </CardHeader>
              <CardContent>
                <a
                  href={view.result.mr_url}
                  target="_blank"
                  rel="noreferrer"
                  className="text-primary underline"
                >
                  Open the merge request
                </a>
              </CardContent>
            </Card>
          ) : null}

          {view.degraded ? null : (
            <Card>
              <CardHeader>
                <CardTitle>Budget</CardTitle>
                <span className="text-[11px] text-muted-foreground">
                  ${view.budget.cost_usd.toFixed(4)}
                </span>
              </CardHeader>
              <CardContent className="flex flex-col gap-4">
                <Meter
                  label="Tokens"
                  value={view.budget.spent_tokens}
                  max={view.budget.total_tokens}
                />
                <Meter
                  label="Plan"
                  value={view.budget.phases.plan.spent}
                  max={view.budget.phases.plan.allowance}
                />
                <Meter
                  label="Implement"
                  value={view.budget.phases.implement.spent}
                  max={view.budget.phases.implement.allowance}
                />
              </CardContent>
            </Card>
          )}
        </div>
      </div>
      {narrow && (view.state === 'RUNNING' || canCancel(view.state)) ? (
        <div className="sticky bottom-0 z-10 -mx-4 -mb-4 flex flex-wrap items-center gap-2 border-t border-border bg-nav px-4 py-3">
          {controls}
        </div>
      ) : null}
    </div>
  )
}
