import { useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { actionError, actionsFor, type ActionSpec } from '@/lib/actions'
import { useAct } from '@/lib/queries'
import { STEP_LABELS } from '@/lib/steps'
import type { RunView } from '@/lib/types'
import { FeedbackDialog } from './FeedbackDialog'
import { PromptBox } from './PromptBox'

function GateContent({ view }: { view: RunView }) {
  if (view.state === 'FAILED') {
    const step = view.error ? `the ${STEP_LABELS[view.error.step]} step` : 'the step that failed'
    return (
      <p>
        Restart runs {step} again. What the run already finished is kept and is not redone, and the
        budget is not reset. Cancel ends the run and puts the ticket back to ready.
      </p>
    )
  }
  const gate = view.gate
  if (gate?.kind === 'plan') {
    return (
      <div className="flex flex-col gap-2">
        <p className="text-[11px] text-muted-foreground">
          Confidence {Math.round(gate.confidence * 100)}%
        </p>
        <pre className="max-h-80 overflow-auto whitespace-pre-wrap break-words rounded-md border border-border bg-background p-3">
          {gate.plan_md}
        </pre>
      </div>
    )
  }
  if (gate?.kind === 'mr') {
    return (
      <div className="flex flex-col gap-2">
        {/^https?:\/\//.test(gate.mr_url) ? (
          <a
            href={gate.mr_url}
            target="_blank"
            rel="noreferrer"
            className="w-fit text-primary underline"
          >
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
                <span className="text-s-done">+{file.additions}</span>{' '}
                <span className="text-s-fail">-{file.deletions}</span>
              </span>
            </li>
          ))}
        </ul>
      </div>
    )
  }
  return <p className="text-muted-foreground">Loading the details...</p>
}

/** The thing waiting on the person: the agent's questions, or one of the two approval gates. */
export function ActionPanel({ view }: { view: RunView }) {
  return view.state === 'AWAITING_ANSWER' ? (
    <PromptBox view={view} />
  ) : (
    <ApprovalPanel view={view} />
  )
}

function ApprovalPanel({ view }: { view: RunView }) {
  const actions = actionsFor(view.state)
  const act = useAct(view.run_id)
  const [open, setOpen] = useState<ActionSpec | null>(null)
  const opener = useRef<HTMLButtonElement | null>(null)

  if (actions.length === 0) return null

  const failed = view.state === 'FAILED'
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
        <CardTitle>
          {failed ? 'Restart or cancel the run' : `Waiting for your approval of the ${waitingOn}`}
        </CardTitle>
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
              disabled={act.isPending || (!failed && view.gate === null)}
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
