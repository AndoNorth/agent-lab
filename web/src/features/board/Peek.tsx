import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { actionError, GATE_OF_APPROVAL, gateActionsFor } from '@/lib/actions'
import { useAct, useRun } from '@/lib/queries'
import type { GateAction, RunView, Size } from '@/lib/types'
import { GateContent } from '@/features/run/ActionPanel'
import { GuardrailPanel } from '@/features/run/GuardrailPanel'

/**
 * What a person reads before approving: the run page's gate content, and the approval as the pre-focused button.
 * Opening the peek never approves. A refused approval (409, the run moved on) is shown here and on the card.
 */
export function ApprovePeek({
  runId,
  action,
  label,
  onSend,
  onDone,
  onError,
}: {
  runId: string
  action: GateAction
  label: string
  /** Called when Approve is pressed, so the card drops an earlier refusal. */
  onSend: () => void
  onDone: () => void
  onError: (message: string) => void
}) {
  const run = useRun(runId)
  const act = useAct(runId)
  const [size, setSize] = useState<Size | null>(null)
  // The peek keeps showing what the person opened it to read, so a run that moves on meanwhile is refused by the
  // engine on Approve (409) and not quietly swapped for the next gate under this gate's button.
  const [read, setRead] = useState<RunView | null>(null)
  if (run.data?.gate?.kind === GATE_OF_APPROVAL[action] && run.data !== read)
    setRead(run.data ?? null)
  const view = read
  const gate = view?.gate
  // The engine refuses an approval that the run page does not offer, such as a spec with problems in its factory block.
  const blocked = view
    ? !gateActionsFor(view.state, gate ?? null).some((a) => a.action === action)
    : false

  if (run.isError && !view) {
    return (
      <p role="alert" className="text-s-fail">
        The run could not be loaded. Close this panel and try again.
      </p>
    )
  }
  if (!view) return <p className="text-muted-foreground">Loading the details...</p>
  return (
    <div className="flex flex-col gap-4">
      <GateContent view={view} size={size} onSize={setSize} />
      {act.isError ? (
        <p role="alert" className="text-s-fail">
          {actionError(act.error)}
        </p>
      ) : null}
      <div className="flex flex-wrap gap-2">
        <Button
          autoFocus
          disabled={act.isPending || blocked}
          onClick={() => {
            onSend()
            act.mutate(
              { action, ...(size && action === 'approve_investigation' ? { size } : {}) },
              { onSuccess: onDone, onError: (error) => onError(actionError(error)) },
            )
          }}
        >
          {act.isPending ? 'Sending...' : label}
        </Button>
      </div>
    </div>
  )
}

/** The budget gate of a run, with the amount filled from the preset size as the run page does. */
export function ExtendPeek({ runId }: { runId: string }) {
  const run = useRun(runId)
  // A view cached before the panel opened may be stale, so the panel waits for its own read.
  if (!run.data || !run.isFetchedAfterMount)
    return <p className="text-muted-foreground">Loading the details...</p>
  if (run.data.state !== 'BUDGET_EXCEEDED')
    return <p role="status">The run moved on, and is no longer waiting on its budget.</p>
  return <GuardrailPanel view={run.data} />
}
