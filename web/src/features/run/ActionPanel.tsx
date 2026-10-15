import { useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { actionsFor, type ActionSpec } from '@/lib/actions'
import { ApiError, errorMessage } from '@/lib/api'
import { useAct } from '@/lib/queries'
import type { RunView } from '@/lib/types'
import { FeedbackDialog } from './FeedbackDialog'

function actionError(error: unknown): string {
  if (error instanceof ApiError && error.status === 409) {
    const state = (error.body as { state?: string } | null)?.state
    return `That action no longer applies${state ? ` (the run is ${state.toLowerCase().replaceAll('_', ' ')})` : ''}. The page is refreshing.`
  }
  return `Could not send the action: ${errorMessage(error)}`
}

function GateContent({ view }: { view: RunView }) {
  const gate = view.gate
  if (gate?.kind === 'plan') {
    return (
      <div className="flex flex-col gap-2">
        <p className="text-[11px] text-muted-foreground">Confidence {Math.round(gate.confidence * 100)}%</p>
        <pre className="max-h-80 overflow-auto whitespace-pre-wrap break-words rounded-md border border-border bg-background p-3">{gate.plan_md}</pre>
      </div>
    )
  }
  if (gate?.kind === 'mr') {
    return (
      <div className="flex flex-col gap-2">
        {/^https?:\/\//.test(gate.mr_url) ? (
          <a href={gate.mr_url} target="_blank" rel="noreferrer" className="w-fit text-primary underline">
            Open the merge request
          </a>
        ) : null}
        <p>{gate.summary}</p>
        <p className="text-[11px] text-muted-foreground">
          {gate.commits} {gate.commits === 1 ? 'commit' : 'commits'} · {gate.files_changed.length}{' '}
          {gate.files_changed.length === 1 ? 'file' : 'files'} changed
        </p>
        <ul aria-label="Files changed" className="flex flex-col gap-0.5">
          {gate.files_changed.map((file) => (
            <li key={file.path} className="flex justify-between gap-3">
              <span className="min-w-0 break-all">{file.path}</span>
              <span className="whitespace-nowrap tabular-nums">
                <span className="text-s-done">+{file.additions}</span> <span className="text-s-fail">-{file.deletions}</span>
              </span>
            </li>
          ))}
        </ul>
      </div>
    )
  }
  return <p className="text-muted-foreground">Loading the details...</p>
}

/** The thing waiting on the person. It renders only for the two human gates. */
export function ActionPanel({ view }: { view: RunView }) {
  const actions = actionsFor(view.state)
  const act = useAct(view.run_id)
  const [open, setOpen] = useState<ActionSpec | null>(null)
  const opener = useRef<HTMLButtonElement | null>(null)

  if (actions.length === 0) return null

  const waitingOn = view.state === 'AWAITING_PLAN_APPROVAL' ? 'plan' : 'merge request'

  function close() {
    setOpen(null)
    act.reset()
    opener.current?.focus()
  }

  function send(spec: ActionSpec, feedback?: string) {
    act.mutate({ action: spec.action, feedback }, { onSuccess: () => setOpen(null) })
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Waiting for your approval of the {waitingOn}</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <GateContent view={view} />
        {act.isError && !open ? (
          <p role="alert" className="text-s-fail">
            {actionError(act.error)}
          </p>
        ) : null}
        <div className="flex flex-wrap gap-2">
          {actions.map((spec) => (
            <Button
              key={spec.action}
              variant={spec.primary ? 'default' : 'outline'}
              autoFocus={spec.primary}
              disabled={act.isPending || view.gate === null}
              onClick={(event) => {
                if (spec.feedback) {
                  opener.current = event.currentTarget
                  act.reset()
                  setOpen(spec)
                } else {
                  send(spec)
                }
              }}
            >
              {spec.label}
            </Button>
          ))}
        </div>
      </CardContent>
      {open ? (
        <FeedbackDialog
          title={open.action === 'reject_plan' ? 'Reject the plan' : 'Request changes'}
          submitLabel={open.action === 'reject_plan' ? 'Send and re-plan' : 'Send and rework'}
          pending={act.isPending}
          error={act.isError ? actionError(act.error) : null}
          onSubmit={(feedback) => send(open, feedback)}
          onCancel={close}
        />
      ) : null}
    </Card>
  )
}
