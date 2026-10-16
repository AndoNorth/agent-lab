import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { errorMessage } from '@/lib/api'
import { useAct } from '@/lib/queries'

/** Cancel is two steps, because a run that is implementing has spent minutes of the GPU that a mis-click would throw away. */
export function CancelRun({ runId }: { runId: string }) {
  const act = useAct(runId)
  const [asking, setAsking] = useState(false)

  if (!asking) {
    return (
      <Button variant="outline" onClick={() => setAsking(true)}>
        Cancel run
      </Button>
    )
  }
  return (
    <div role="group" aria-label="Confirm cancel" className="flex flex-wrap items-center gap-2">
      <span>Stop this run?</span>
      <Button
        variant="outline"
        className="border-s-fail text-s-fail"
        disabled={act.isPending}
        onClick={() => act.mutate({ action: 'cancel' }, { onSuccess: () => setAsking(false) })}
      >
        Yes, cancel it
      </Button>
      <Button variant="outline" disabled={act.isPending} onClick={() => setAsking(false)}>
        Keep running
      </Button>
      {act.isError ? (
        <span role="alert" className="text-s-fail">
          Could not cancel: {errorMessage(act.error)}
        </span>
      ) : null}
    </div>
  )
}
