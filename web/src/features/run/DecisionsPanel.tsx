import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { actionError } from '@/lib/actions'
import { figureNotesFrom } from '@/lib/figures'
import { useAct, useArtifact } from '@/lib/queries'
import type { Decision, DecisionsFile, RunView } from '@/lib/types'
import { SpecDecisions } from './SpecDecisions'
import { SpecFigures } from './SpecFigures'
import { SpecView } from './SpecView'
import { VisualFrame } from './VisualFrame'

import { answersFrom, type Draft } from './answersFrom'

function DecisionCard({
  decision,
  draft,
  onChange,
  runId,
  decisionsVersion,
}: {
  runId: string
  decisionsVersion: number
  decision: Decision
  draft: Draft
  onChange: (draft: Draft) => void
}) {
  const own = draft.text.trim() !== ''
  return (
    <fieldset className="flex flex-col gap-2 rounded-md border border-border p-3">
      <legend className="px-1 font-medium">{decision.title}</legend>
      {decision.why ? <p className="text-muted-foreground">{decision.why}</p> : null}
      {decision.visual ? (
        <VisualFrame
          runId={runId}
          name={decision.visual.artifact}
          decisionsVersion={decisionsVersion}
          title={`Picture for ${decision.title}`}
        />
      ) : null}
      {decision.reason ? (
        <details className="text-[13px]">
          <summary className="cursor-pointer text-muted-foreground">Reason</summary>
          <p>{decision.reason}</p>
        </details>
      ) : null}
      {decision.options.map((option) => (
        <label key={option.id} className="flex items-start gap-2">
          <input
            type="radio"
            name={decision.id}
            value={option.id}
            checked={!own && draft.option === option.id}
            onChange={() => onChange({ option: option.id, text: '' })}
            className="mt-1"
          />
          <span className="flex flex-col">
            <span>
              {option.label}
              {option.id === decision.recommended ? (
                <span className="ml-2 rounded bg-primary/15 px-1.5 text-[11px] text-primary">
                  Recommended
                </span>
              ) : null}
            </span>
            {option.tradeoff ? (
              <span className="text-[11px] text-muted-foreground">{option.tradeoff}</span>
            ) : null}
          </span>
        </label>
      ))}
      <label className="flex flex-col gap-1">
        <span className="text-[11px] text-muted-foreground">Or say it in your own words</span>
        <textarea
          value={draft.text}
          onChange={(event) => onChange({ ...draft, text: event.target.value })}
          rows={2}
          className="rounded-md border border-border bg-background p-2"
        />
      </label>
    </fieldset>
  )
}

/** The decisions round: one card per open decision beside the draft spec, stacked with the spec last when narrow. */
export function DecisionsPanel({ view }: { view: RunView }) {
  const gate = view.gate?.kind === 'decisions' ? view.gate : null
  const decisionsRef = gate?.artifacts.find((a) => a.name === 'decisions.json')
  const specJsonRef = gate?.artifacts.find((a) => a.name === 'spec.json')
  const found = useArtifact(
    view.run_id,
    'decisions.json',
    decisionsRef?.version ?? 0,
    decisionsRef !== undefined,
  )
  const act = useAct(view.run_id)
  const [drafts, setDrafts] = useState<Record<string, Draft>>({})
  const [notes, setNotes] = useState<Record<string, string>>({})
  if (!gate || !decisionsRef) return null

  let file: DecisionsFile | null = null
  try {
    file = found.data ? (JSON.parse(found.data.content) as DecisionsFile) : null
  } catch {
    file = null
  }
  const open = file?.decisions.filter((d) => gate.open.includes(d.id)) ?? []

  return (
    <Card>
      <CardHeader>
        <CardTitle>
          Waiting for your decisions, round {gate.round} of {gate.round + gate.rounds_left - 1}
        </CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {found.isError || (found.data && !file) ? (
          <p role="alert" className="text-s-fail">
            The decisions could not be loaded. Reload the page to try again.
          </p>
        ) : !file ? (
          <p className="text-muted-foreground">Loading the decisions...</p>
        ) : (
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <div className="flex flex-col gap-3">
              <p className="text-muted-foreground">{file.destination}</p>
              {open.map((decision) => (
                <DecisionCard
                  key={decision.id}
                  decision={decision}
                  runId={view.run_id}
                  decisionsVersion={decisionsRef.version}
                  draft={drafts[decision.id] ?? { option: decision.recommended, text: '' }}
                  onChange={(draft) => setDrafts((all) => ({ ...all, [decision.id]: draft }))}
                />
              ))}
              <SpecFigures
                runId={view.run_id}
                specRef={specJsonRef}
                notes={notes}
                onNotes={setNotes}
              />
              <SpecDecisions runId={view.run_id} specRef={specJsonRef} />
            </div>
            <SpecView view={view} artifacts={gate.artifacts} />
          </div>
        )}
        {act.isError ? (
          <p role="alert" className="text-s-fail">
            {actionError(act.error)}
          </p>
        ) : null}
        <div className="flex flex-wrap gap-2">
          <Button
            autoFocus
            disabled={act.isPending || open.length === 0}
            onClick={() =>
              act.mutate({
                action: 'answer_decisions',
                decisions: answersFrom(open, drafts),
                figureNotes: figureNotesFrom(notes),
              })
            }
          >
            Send answers
          </Button>
          {figureNotesFrom(notes).length > 0 ? (
            <Button
              variant="outline"
              disabled={act.isPending}
              onClick={() =>
                act.mutate({
                  action: 'answer_decisions',
                  decisions: [],
                  figureNotes: figureNotesFrom(notes),
                })
              }
            >
              Redraw figures only
            </Button>
          ) : null}
        </div>
      </CardContent>
    </Card>
  )
}
