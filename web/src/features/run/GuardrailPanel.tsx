import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { actionError } from '@/lib/actions'
import { formatClock, timeLeft } from '@/lib/format'
import { useAct } from '@/lib/queries'
import { STEP_LABELS } from '@/lib/steps'
import type { Gate, RunView } from '@/lib/types'
import { useNow } from '@/lib/useNow'

const PHASE_LABEL: Record<string, string> = { plan: 'plan', implement: 'implement' }

/** What a guardrail has done to the run: the budget gate, a pause, or a call that is being retried. */
export function GuardrailPanel({ view }: { view: RunView }) {
  if (view.degraded) return null
  if (view.state === 'BUDGET_EXCEEDED' && view.gate?.kind === 'budget')
    return <BudgetGate runId={view.run_id} gate={view.gate} />
  if (view.state === 'PAUSED') return <PausedPanel view={view} />
  if (view.state === 'RUNNING' && view.retry) return <RetryNotice retry={view.retry} />
  return null
}

function BudgetGate({ runId, gate }: { runId: string; gate: Extract<Gate, { kind: 'budget' }> }) {
  const act = useAct(runId)
  const [tokens, setTokens] = useState(String(gate.default_extend_tokens))
  const amount = Number(tokens)
  const valid = Number.isInteger(amount) && amount > 0
  const phase = PHASE_LABEL[gate.phase] ?? gate.phase

  return (
    <Card>
      <CardHeader>
        <CardTitle>Budget exceeded</CardTitle>
        <span className="text-[11px] text-muted-foreground">
          {gate.spent.toLocaleString()} of {gate.allowance.toLocaleString()} tokens
        </span>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <p>
          The {phase} step used {gate.spent.toLocaleString()} of its{' '}
          {gate.allowance.toLocaleString()} tokens and stopped before it was done. What it finished
          is kept and is not redone. Extend the allowance to let it carry on, or cancel the run.
        </p>
        <form
          className="flex flex-wrap items-end gap-2"
          onSubmit={(event) => {
            event.preventDefault()
            if (valid) act.mutate({ action: 'extend_budget', tokens: amount })
          }}
        >
          <label className="flex flex-col gap-1">
            <span className="label">Tokens to add</span>
            <input
              type="number"
              min={1}
              value={tokens}
              onChange={(event) => setTokens(event.target.value)}
              className="h-7 w-36 rounded-md border border-border bg-background px-2 tabular-nums"
            />
          </label>
          <Button type="submit" disabled={!valid || act.isPending}>
            Extend
          </Button>
        </form>
        {act.isError ? (
          <p role="alert" className="text-s-fail">
            {actionError(act.error)}
          </p>
        ) : null}
      </CardContent>
    </Card>
  )
}

function PausedPanel({ view }: { view: RunView }) {
  const act = useAct(view.run_id)
  const now = useNow()
  const limited = view.pause?.reason === 'rate_limit'
  const resumeAfter = view.pause?.resume_after
  const left = limited && resumeAfter ? timeLeft(resumeAfter, now) : null

  return (
    <Card>
      <CardHeader>
        <CardTitle>Paused</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {limited ? (
          <p>
            The shared inference limit was reached, so this run stopped before its next model call.
            {resumeAfter
              ? ` Resume unlocks at ${formatClock(resumeAfter)}${left ? ` (in ${left})` : ''}.`
              : ''}
          </p>
        ) : (
          <p>The run paused when its last step finished. Nothing is running.</p>
        )}
        <div>
          <Button
            disabled={left !== null || act.isPending}
            onClick={() => act.mutate({ action: 'resume' })}
          >
            Resume
          </Button>
        </div>
        {act.isError ? (
          <p role="alert" className="text-s-fail">
            {actionError(act.error)}
          </p>
        ) : null}
      </CardContent>
    </Card>
  )
}

function RetryNotice({ retry }: { retry: NonNullable<RunView['retry']> }) {
  const now = useNow()
  const next = retry.next_retry_at ? timeLeft(retry.next_retry_at, now) : null
  return (
    <div role="status" className="rounded-lg border border-s-retry bg-s-retry/10 p-4">
      <p className="font-semibold text-s-retry">
        Retrying {STEP_LABELS[retry.step].toLowerCase()}: attempt {retry.attempt}
        {retry.max_attempts ? ` of ${retry.max_attempts}` : ''}
      </p>
      <p className="break-words">Last error: {retry.last_error}</p>
      <p className="text-[11px] text-muted-foreground">
        {next ? `Next try in ${next}.` : 'Trying again now.'}
      </p>
    </div>
  )
}

/** Pause is asked for while the run works, and taken when the step in flight is done. */
export function PauseRun({ view }: { view: RunView }) {
  const act = useAct(view.run_id)
  if (view.state !== 'RUNNING') return null
  const pausing = view.pause_requested
  return (
    <>
      <Button
        variant="outline"
        disabled={pausing || act.isPending}
        title={
          pausing
            ? 'The run pauses when the step in flight finishes'
            : 'Pause when the step in flight finishes'
        }
        onClick={() => act.mutate({ action: 'pause' })}
      >
        {pausing ? 'Pausing...' : 'Pause'}
      </Button>
      {act.isError ? (
        <span role="alert" className="text-s-fail">
          {actionError(act.error)}
        </span>
      ) : null}
    </>
  )
}
