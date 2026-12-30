import {
  ChevronDown,
  Circle,
  CircleCheck,
  CircleDollarSign,
  CircleMinus,
  CircleX,
  Hourglass,
  Loader,
} from 'lucide-react'
import type { Step, StepRow } from '@/lib/types'
import { STEP_LABELS, stepProgress } from '@/lib/steps'
import { formatDuration } from '@/lib/format'
import { cn } from '@/lib/utils'

function StatusIcon({ status, budgetStop }: { status: StepRow['status']; budgetStop: boolean }) {
  if (budgetStop) return <CircleDollarSign size={14} className="text-s-budget" aria-hidden="true" />
  if (status === 'done') return <CircleCheck size={14} className="text-s-done" aria-hidden="true" />
  if (status === 'skipped')
    return <CircleMinus size={14} className="text-muted-foreground" aria-hidden="true" />
  if (status === 'failed') return <CircleX size={14} className="text-s-fail" aria-hidden="true" />
  if (status === 'waiting')
    return <Hourglass size={14} className="text-s-wait" aria-hidden="true" />
  if (status === 'running' || status === 'retrying')
    return <Loader size={14} className="animate-spin text-s-run" aria-hidden="true" />
  return <Circle size={14} className="text-muted-foreground" aria-hidden="true" />
}

/** A count and its unit joined by no-break spaces, so the narrow Steps column wraps between facts, never inside one. */
function count(n: number, one: string, many: string): string {
  return `${n.toLocaleString()} ${n === 1 ? one : many}`.replaceAll(' ', '\u00a0')
}

/** The small print of a step: retries, the model that ran, its tokens, and for the agent its turns and tool calls. */
function facts(row: StepRow, retries: number): string[] {
  const detail = row.detail
  const parts: string[] = []
  if (row.status === 'skipped') parts.push(`Skipped${detail?.skipped ? `: ${detail.skipped}` : ''}`)
  if (retries > 0) parts.push(count(retries, 'retry', 'retries'))
  if (detail?.model) parts.push(detail.effort ? `${detail.model} (${detail.effort})` : detail.model)
  if (detail?.ci) parts.push(`CI ${detail.ci}`)
  if (detail?.fix_attempts)
    parts.push(count(detail.fix_attempts, 'CI fix attempt', 'CI fix attempts'))
  if (row.tokens > 0) parts.push(count(row.tokens, 'tokens', 'tokens'))
  if (detail?.turns) parts.push(count(detail.turns, 'turn', 'turns'))
  if (detail?.tool_calls) parts.push(count(detail.tool_calls, 'tool call', 'tool calls'))
  return parts
}

interface TimelineProps {
  steps: StepRow[]
  current?: Step | null
  /** The run is at the budget gate: the step that stopped spent its allowance, which is not a failure. */
  budgetStopped?: boolean
}

export function StepTimeline({ steps, current, budgetStopped = false }: TimelineProps) {
  const stopped = budgetStopped ? steps.map((row) => row.status).lastIndexOf('failed') : -1
  return (
    <ol aria-label="Steps" className="flex flex-col gap-0.5">
      {steps.map((row, index) => {
        const isCurrent =
          row.step === current &&
          (row.status === 'running' || row.status === 'retrying' || row.status === 'waiting')
        const retries = row.attempts - 1
        return (
          <li
            key={`${row.step}-${row.iteration}`}
            aria-current={isCurrent ? 'step' : undefined}
            className={cn(
              'grid grid-cols-[18px_minmax(0,1fr)] gap-2 px-2 py-2',
              isCurrent && 'border-l-2 border-s-wait bg-s-wait/10',
            )}
          >
            <StatusIcon status={row.status} budgetStop={index === stopped} />
            <div className="min-w-0">
              <div className="flex justify-between gap-2">
                <span className="font-semibold">
                  {STEP_LABELS[row.step]}
                  {row.iteration > 1 ? ` #${row.iteration}` : ''}
                </span>
                <span className="text-muted-foreground">{formatDuration(row.duration_ms)}</span>
              </div>
              <div className="break-words text-[11px] text-muted-foreground">
                {facts(row, retries).join(' · ')}
              </div>
              {row.answers?.map((pair, i) => (
                <div key={i} className="break-words text-[11px] italic text-muted-foreground">
                  “{pair.answer}”
                </div>
              ))}
              {row.feedback ? (
                <div className="break-words text-[11px] italic text-muted-foreground">
                  “{row.feedback}”
                </div>
              ) : null}
              {row.last_error ? (
                <div
                  className={cn(
                    'break-words text-[11px]',
                    index === stopped ? 'text-s-budget' : 'text-s-fail',
                  )}
                >
                  {row.last_error}
                </div>
              ) : null}
            </div>
          </li>
        )
      })}
    </ol>
  )
}

/** The narrow-screen timeline: one line that says where the run is, and the full list behind it. */
export function StepsAccordion({ steps, current, budgetStopped }: TimelineProps) {
  const finished = steps.filter((row) => row.status === 'done' || row.status === 'skipped').length
  return (
    <details className="group rounded-lg border border-border bg-card">
      <summary className="flex cursor-pointer list-none items-center justify-between gap-2 px-4 py-2.5 [&::-webkit-details-marker]:hidden">
        <span className="label">Steps</span>
        <span className="text-[11px]">{stepProgress(current ?? null, finished)}</span>
        <ChevronDown
          size={14}
          aria-hidden="true"
          className="text-muted-foreground transition-transform group-open:rotate-180"
        />
      </summary>
      <div className="border-t border-border p-2">
        <StepTimeline steps={steps} current={current} budgetStopped={budgetStopped} />
      </div>
    </details>
  )
}
