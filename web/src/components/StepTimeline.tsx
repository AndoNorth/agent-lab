import { CheckCircle2, Circle, Hourglass, Loader, XCircle } from 'lucide-react'
import type { Step, StepRow } from '@/lib/types'
import { formatDuration } from '@/lib/format'
import { cn } from '@/lib/utils'

const LABELS: Record<Step, string> = {
  fetch_ticket: 'Fetch ticket',
  plan: 'Plan',
  answer: 'Answer',
  approve_plan: 'Approve plan',
  implement: 'Implement',
  open_mr: 'Open MR',
  review_mr: 'Review MR',
  comment: 'Comment',
}

function StatusIcon({ status }: { status: StepRow['status'] }) {
  if (status === 'done')
    return <CheckCircle2 size={14} className="text-s-done" aria-hidden="true" />
  if (status === 'failed') return <XCircle size={14} className="text-s-fail" aria-hidden="true" />
  if (status === 'waiting')
    return <Hourglass size={14} className="text-s-wait" aria-hidden="true" />
  if (status === 'running' || status === 'retrying')
    return <Loader size={14} className="animate-spin text-s-run" aria-hidden="true" />
  return <Circle size={14} className="text-muted-foreground" aria-hidden="true" />
}

/** The small print of a step: retries, the model that ran, its tokens, and for the agent its turns and tool calls. */
function facts(row: StepRow, retries: number): string[] {
  const detail = row.detail
  const parts: string[] = []
  if (retries > 0) parts.push(`${retries} ${retries === 1 ? 'retry' : 'retries'}`)
  if (detail?.model) parts.push(detail.model)
  if (row.tokens > 0) parts.push(`${row.tokens.toLocaleString()} tokens`)
  if (detail?.turns) parts.push(`${detail.turns} ${detail.turns === 1 ? 'turn' : 'turns'}`)
  if (detail?.tool_calls)
    parts.push(`${detail.tool_calls} ${detail.tool_calls === 1 ? 'tool call' : 'tool calls'}`)
  return parts
}

export function StepTimeline({ steps, current }: { steps: StepRow[]; current?: Step | null }) {
  return (
    <ol aria-label="Steps" className="flex flex-col gap-0.5">
      {steps.map((row) => {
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
            <StatusIcon status={row.status} />
            <div className="min-w-0">
              <div className="flex justify-between gap-2">
                <span className="font-semibold">
                  {LABELS[row.step]}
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
                <div className="break-words text-[11px] text-s-fail">{row.last_error}</div>
              ) : null}
            </div>
          </li>
        )
      })}
    </ol>
  )
}
