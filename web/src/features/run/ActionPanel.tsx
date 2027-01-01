import { useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import { Markdown } from '@/components/Markdown'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { actionError, actionsFor, type ActionSpec } from '@/lib/actions'
import { splitFrontMatter } from '@/lib/frontMatter'
import { useAct, useArtifact } from '@/lib/queries'
import { STEP_LABELS } from '@/lib/steps'
import type { ArtifactRef, Baseline, RunView, Size } from '@/lib/types'
import { FeedbackDialog } from './FeedbackDialog'
import { DecisionsPanel } from './DecisionsPanel'
import { PromptBox } from './PromptBox'
import { SpecDecisions } from './SpecDecisions'
import { SpecFigures } from './SpecFigures'
import { SpecView } from './SpecView'

const SIZES: Size[] = ['small', 'medium', 'large']

/** The findings of the investigation, with the size a person may change before approving. */
function InvestigationGate({
  runId,
  artifact,
  reworksLeft,
  size,
  onSize,
}: {
  runId: string
  artifact: ArtifactRef
  reworksLeft: number
  size: Size | null
  onSize: (size: Size) => void
}) {
  const found = useArtifact(runId, artifact.name, artifact.version)
  if (found.isError) {
    return (
      <p role="alert" className="text-s-fail">
        The findings could not be loaded. Reload the page to try again.
      </p>
    )
  }
  if (!found.data) return <p className="text-muted-foreground">Loading the findings...</p>
  const { head, body } = splitFrontMatter(found.data.content)
  const chosen = size ?? SIZES.find((s) => s === head.size) ?? null
  return (
    <div className="flex flex-col gap-3">
      <p className="text-[11px] text-muted-foreground">
        {head.tag ? `${head.tag} · ` : ''}version {artifact.version}
        {head.base_sha ? ` · at ${head.base_sha.slice(0, 7)}` : ''}
      </p>
      <fieldset className="flex flex-wrap items-center gap-3">
        <legend className="sr-only">Size of the change</legend>
        <span className="text-[11px] text-muted-foreground">Size</span>
        {SIZES.map((option) => (
          <label key={option} className="flex items-center gap-1">
            <input
              type="radio"
              name="size"
              value={option}
              checked={chosen === option}
              onChange={() => onSize(option)}
            />
            {option}
          </label>
        ))}
      </fieldset>
      <div className="max-h-96 overflow-auto rounded-md border border-border bg-background p-3">
        <Markdown>{body}</Markdown>
      </div>
      <p className="text-[11px] text-muted-foreground">
        {reworksLeft > 0
          ? `You can send the findings back ${reworksLeft} more ${reworksLeft === 1 ? 'time' : 'times'}.`
          : 'The findings were sent back as often as allowed. Approve them or cancel the run.'}
      </p>
    </div>
  )
}

function GateContent({
  view,
  size,
  onSize,
}: {
  view: RunView
  size: Size | null
  onSize: (size: Size) => void
}) {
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
  if (gate?.kind === 'investigation') {
    return (
      <InvestigationGate
        runId={view.run_id}
        artifact={gate.artifact}
        reworksLeft={gate.reworks_left}
        size={size}
        onSize={onSize}
      />
    )
  }
  if (gate?.kind === 'spec') {
    // A run view stored before warnings existed has no list.
    const warnings = gate.warnings ?? []
    return (
      <div className="flex flex-col gap-3">
        {gate.open.length > 0 ? (
          <p className="text-[11px] text-muted-foreground">
            {gate.open.length} {gate.open.length === 1 ? 'decision is' : 'decisions are'} still
            open. The decision rounds are used up, so approve the spec as it stands or send it back.
          </p>
        ) : null}
        {gate.problems.length > 0 ? (
          <div role="alert" className="rounded-md border border-s-fail p-3 text-s-fail">
            <p>
              The spec cannot be approved until its factory block is fixed. Send it back to have it
              revised.
            </p>
            <ul className="list-disc pl-5">
              {gate.problems.map((problem) => (
                <li key={problem}>{problem}</li>
              ))}
            </ul>
          </div>
        ) : null}
        {warnings.length > 0 ? (
          <div role="status" className="rounded-md border border-s-wait p-3">
            <p>The spec's factory block has warnings. You can still approve.</p>
            <ul className="list-disc pl-5">
              {warnings.map((warning) => (
                <li key={warning}>{warning}</li>
              ))}
            </ul>
          </div>
        ) : null}
        {gate.overlaps.length > 0 ? (
          <div role="status" className="rounded-md border border-s-wait p-3">
            <p>Other runs in flight work in the same domains. You can still approve.</p>
            <ul className="list-disc pl-5">
              {gate.overlaps.map((other) => (
                <li key={other.run_id}>
                  {other.run_id}: {other.domains.join(', ')}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        <SpecView view={view} artifacts={gate.artifacts} />
        <SpecFigures
          runId={view.run_id}
          specRef={gate.artifacts.find((a) => a.name === 'spec.json')}
        />
        <SpecDecisions
          runId={view.run_id}
          specRef={gate.artifacts.find((a) => a.name === 'spec.json')}
          reopenable={gate.reopenable}
        />
        {gate.baseline ? <BaselineNote baseline={gate.baseline} /> : null}
        <p className="text-[11px] text-muted-foreground">
          {gate.revisions_left > 0
            ? `You can send the spec back ${gate.revisions_left} more ${gate.revisions_left === 1 ? 'time' : 'times'}.`
            : 'The spec was sent back as often as allowed. Approve it or cancel the run.'}
        </p>
      </div>
    )
  }
  if (gate?.kind === 'plan') {
    return (
      <div className="flex flex-col gap-2">
        <p className="text-[11px] text-muted-foreground">
          Confidence {Math.round(gate.confidence * 100)}%
        </p>
        {gate.baseline ? <BaselineNote baseline={gate.baseline} /> : null}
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
  if (view.state === 'AWAITING_DECISIONS') return <DecisionsPanel view={view} />
  return view.state === 'AWAITING_ANSWER' ? (
    <PromptBox view={view} />
  ) : (
    <ApprovalPanel view={view} />
  )
}

function ApprovalPanel({ view }: { view: RunView }) {
  const gate = view.gate
  // After the last rework the findings can only be approved, so the send back action goes.
  const actions = actionsFor(view.state).filter(
    (spec) =>
      !(
        spec.action === 'request_changes' &&
        gate?.kind === 'investigation' &&
        gate.reworks_left === 0
      ) &&
      !(spec.action === 'request_changes' && gate?.kind === 'spec' && gate.revisions_left === 0) &&
      !(spec.action === 'approve_spec' && gate?.kind === 'spec' && gate.problems.length > 0),
  )
  const act = useAct(view.run_id)
  const [size, setSize] = useState<Size | null>(null)
  const investigating = view.state === 'AWAITING_INVESTIGATION_APPROVAL'
  const [open, setOpen] = useState<ActionSpec | null>(null)
  const opener = useRef<HTMLButtonElement | null>(null)

  if (actions.length === 0) return null

  const failed = view.state === 'FAILED'
  const speccing = view.state === 'AWAITING_SPEC_APPROVAL'
  const waitingOn = investigating
    ? 'investigation'
    : speccing
      ? 'spec'
      : view.state === 'AWAITING_PLAN_APPROVAL'
        ? 'plan'
        : 'merge request'

  function close() {
    setOpen(null)
    act.reset()
    opener.current?.focus()
  }

  function send(spec: ActionSpec, feedback?: string) {
    act.mutate(
      { action: spec.action, feedback, ...(investigating && size ? { size } : {}) },
      { onSuccess: () => setOpen(null) },
    )
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>
          {failed ? 'Restart or cancel the run' : `Waiting for your approval of the ${waitingOn}`}
        </CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <GateContent view={view} size={size} onSize={setSize} />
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
          title={
            speccing
              ? 'Send the spec back'
              : investigating
                ? 'Send the findings back'
                : open.action === 'reject_plan'
                  ? 'Reject the plan'
                  : 'Request changes'
          }
          submitLabel={
            speccing
              ? 'Send and revise the spec'
              : investigating
                ? 'Send and investigate again'
                : open.action === 'reject_plan'
                  ? 'Send and re-plan'
                  : 'Send and rework'
          }
          pending={act.isPending}
          error={act.isError ? actionError(act.error) : null}
          onSubmit={(feedback) => send(open, feedback)}
          onCancel={close}
        />
      ) : null}
    </Card>
  )
}

/** What the base commit looked like before the agent touched it, so a red check is not blamed on the run. */
export function BaselineNote({ baseline }: { baseline: Baseline }) {
  let text: string
  if (baseline.status === 'none' || baseline.status === 'unavailable') {
    text = `No baseline${baseline.reason ? `: ${baseline.reason}` : ''}.`
  } else if (baseline.status === 'incomplete') {
    text =
      'Baseline incomplete: a check did not finish on the base commit, so it is not a record of what passes.'
  } else if (baseline.red) {
    text = `Baseline: ${baseline.red} of ${baseline.total} checks are already red on the base commit.`
  } else {
    text = `Baseline: all ${baseline.total} checks pass on the base commit.`
  }
  const failing = baseline.failing ?? []
  return (
    <div
      data-testid="baseline-note"
      className="flex flex-col gap-1 text-[11px] text-muted-foreground"
    >
      <p>{text}</p>
      {failing.length ? (
        <ul className="list-disc pl-4 font-mono">
          {failing.map((c) => (
            <li key={c}>{c}</li>
          ))}
        </ul>
      ) : null}
    </div>
  )
}
