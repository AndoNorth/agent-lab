import { useState } from 'react'
import { errorMessage } from '@/lib/api'
import { dollars, formatWait, METRICS_WINDOWS, percent } from '@/lib/metricsView'
import { useMetrics } from '@/lib/queries'
import { STEP_LABELS } from '@/lib/steps'
import type { MetricsWindow } from '@/lib/types'
import { Tile } from './Tile'

const DEFAULT_WINDOW: MetricsWindow = '24h'

export function ResourcesPage() {
  const [window, setWindow] = useState<MetricsWindow>(DEFAULT_WINDOW)
  const summary = useMetrics('summary', window)
  const flow = useMetrics('flow', window)
  const cost = useMetrics('cost', window)
  const error = summary.error ?? flow.error ?? cost.error
  const split = flow.data?.runs_in_flight
  const pass = summary.data?.flow.first_pass_success
  const perPr = cost.data?.cost_per_merged_pr
  const gates = (flow.data?.gate_waits ?? []).filter((g) => g.p90_ms.value !== null)
  const longest = Math.max(1, ...gates.map((g) => g.p90_ms.value ?? 0))

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-[15px] font-bold">Resources</h1>
        <label className="flex items-center gap-2 text-[11px]">
          Window
          <select
            aria-label="Window"
            value={window}
            onChange={(e) => setWindow(e.target.value as MetricsWindow)}
            className="h-7 rounded-md border border-border bg-card px-1.5 text-[12px]"
          >
            {METRICS_WINDOWS.map((w) => (
              <option key={w.key} value={w.key}>
                {w.label}
              </option>
            ))}
          </select>
        </label>
      </div>
      {error ? (
        <p role="alert" className="text-s-fail">
          Could not load the metrics: {errorMessage(error)}
        </p>
      ) : null}
      <section aria-label="Flow" className="flex flex-col gap-2">
        <h2 className="text-[11px] font-bold uppercase tracking-[0.04em]">Flow</h2>
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          <Tile
            label="Runs in flight"
            value={
              summary.data?.flow.runs_in_flight.value === null || !summary.data
                ? null
                : String(summary.data.flow.runs_in_flight.value)
            }
            detail={
              split
                ? `${split.running.value ?? '?'} running, ${split.waiting_on_you.value ?? '?'} waiting on you, ${split.in_review.value ?? '?'} in review`
                : null
            }
            note={
              summary.data?.flow.runs_in_flight.partial ? 'The live runs could not be read' : null
            }
          />
          <Tile
            label="First-pass success"
            value={percent(pass)}
            note={
              pass && pass.value === null
                ? 'No run has ended in the window'
                : pass?.partial
                  ? 'Partly measured: a retry that succeeded is not counted'
                  : null
            }
          />
          <Tile
            label="Cost per merged PR"
            value={dollars(perPr)}
            detail={perPr ? `${perPr.merged_prs} merged` : null}
            note={
              perPr && perPr.value === null
                ? 'No run merged in the window'
                : perPr?.partial
                  ? 'Partly measured'
                  : null
            }
          />
          <Tile
            label="Send-backs per run"
            value={
              summary.data?.flow.send_backs_per_run.value == null
                ? null
                : summary.data.flow.send_backs_per_run.value.toFixed(2)
            }
          />
        </div>
      </section>
      <section aria-label="Waits at gates" className="flex flex-col gap-2">
        <h2 className="text-[11px] font-bold uppercase tracking-[0.04em]">Waits at gates</h2>
        {flow.data && gates.length === 0 ? (
          <p className="text-muted-foreground">No gate wait was recorded in the window.</p>
        ) : null}
        <ul className="flex flex-col gap-2">
          {gates.map((g) => (
            <li
              key={g.step}
              data-gate={g.step}
              className="grid grid-cols-[10rem_1fr_auto] items-center gap-3"
            >
              <span>{STEP_LABELS[g.step]}</span>
              <span aria-hidden="true" className="relative h-4 rounded-sm bg-muted">
                <span
                  className="absolute inset-y-0 left-0 rounded-sm bg-primary/40"
                  style={{ width: `${((g.p90_ms.value ?? 0) / longest) * 100}%` }}
                />
                <span
                  className="absolute inset-y-0 left-0 rounded-sm bg-primary"
                  style={{ width: `${((g.p50_ms.value ?? 0) / longest) * 100}%` }}
                />
              </span>
              <span className="text-[11px] text-muted-foreground">
                median {formatWait(g.p50_ms.value)}, 90th percentile {formatWait(g.p90_ms.value)}
              </span>
            </li>
          ))}
        </ul>
      </section>
    </div>
  )
}
