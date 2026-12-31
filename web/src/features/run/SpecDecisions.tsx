import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { actionError } from '@/lib/actions'
import { useAct, useArtifact } from '@/lib/queries'
import { compareSpecs } from '@/lib/specCompare'
import type { ArtifactRef, SpecDecision, SpecFile } from '@/lib/types'

type Filter = 'all' | SpecDecision['tier']

const FILTERS: { id: Filter; label: string }[] = [
  { id: 'all', label: 'All' },
  { id: 'ask', label: 'Asked' },
  { id: 'agent', label: 'Agent calls' },
  { id: 'fact', label: 'Facts' },
]
const TIER_LABEL: Record<SpecDecision['tier'], string> = {
  ask: 'Asked',
  agent: 'Agent call',
  fact: 'Fact',
}

function parseSpec(content: string | undefined): SpecFile | null {
  if (!content) return null
  try {
    return JSON.parse(content) as SpecFile
  } catch {
    return null
  }
}

function answerText(d: SpecDecision): string {
  if (d.status === 'held') return 'Waiting for a later round'
  if (d.status === 'open') return 'Waiting for an answer'
  const option = d.options?.find((o) => o.id === d.answer)
  const text = option?.label ?? d.answer ?? 'No answer'
  return d.answered_by ? `${text} (${d.answered_by === 'agent' ? 'the agent' : 'you'})` : text
}

function Row({
  decision,
  canReopen,
  pending,
  onReopen,
}: {
  decision: SpecDecision
  canReopen: boolean
  pending: boolean
  onReopen: () => void
}) {
  return (
    <li className="flex flex-col gap-1 rounded-md border border-border p-2">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <span className="font-medium">{decision.title}</span>
        <span className="flex items-center gap-2 text-[11px] text-muted-foreground">
          <span className="rounded bg-muted px-1.5">{TIER_LABEL[decision.tier]}</span>
          <span>score {decision.score}</span>
          {decision.reopens ? <span>reopened {decision.reopens}x</span> : null}
        </span>
      </div>
      <p className="text-muted-foreground">{answerText(decision)}</p>
      {decision.citation ? (
        <p className="text-[11px] text-muted-foreground">Source: {decision.citation}</p>
      ) : null}
      <div className="flex flex-wrap items-center justify-between gap-2">
        {decision.reason ? (
          <details className="text-[13px]">
            <summary className="cursor-pointer text-muted-foreground">Why</summary>
            <p>{decision.reason}</p>
          </details>
        ) : (
          <span />
        )}
        {canReopen ? (
          <Button
            variant="outline"
            disabled={pending}
            aria-label={`Reopen ${decision.title}`}
            onClick={onReopen}
          >
            Reopen
          </Button>
        ) : null}
      </div>
    </li>
  )
}

function Compare({
  runId,
  spec,
  specRef,
}: {
  runId: string
  spec: SpecFile
  specRef: ArtifactRef
}) {
  const [from, setFrom] = useState<number>(spec.parent ?? Math.max(1, specRef.version - 1))
  const earlier = useArtifact(runId, 'spec.json', from, from !== specRef.version)
  const before = parseSpec(earlier.data?.content)
  const diff = before ? compareSpecs(before, spec) : null
  const versions = Array.from({ length: specRef.version - 1 }, (_, i) => i + 1)
  const nothing =
    diff &&
    diff.added.length + diff.removed.length + diff.changed.length + diff.reopened.length === 0
  return (
    <section aria-label="Compare versions" className="flex flex-col gap-2">
      <label className="flex items-center gap-2">
        <span className="text-[11px] text-muted-foreground">
          Compare version {specRef.version} with
        </span>
        <select
          value={from}
          onChange={(event) => setFrom(Number(event.target.value))}
          className="rounded-md border border-border bg-background px-2 py-1"
        >
          {versions.map((v) => (
            <option key={v} value={v}>
              version {v}
            </option>
          ))}
        </select>
      </label>
      {earlier.isError ? (
        <p role="alert" className="text-s-fail">
          That version could not be loaded.
        </p>
      ) : !diff ? (
        <p className="text-muted-foreground">Loading version {from}...</p>
      ) : nothing ? (
        <p className="text-muted-foreground">No decision differs between the two versions.</p>
      ) : (
        <ul aria-label="Differences" className="flex flex-col gap-1">
          {diff.added.map((d) => (
            <li key={`a-${d.id}`}>
              <span className="mr-2 rounded bg-s-done/15 px-1.5 text-[11px] text-s-done">
                Added
              </span>
              {d.title}
            </li>
          ))}
          {diff.removed.map((d) => (
            <li key={`r-${d.id}`}>
              <span className="mr-2 rounded bg-s-pause/15 px-1.5 text-[11px] text-s-pause">
                Removed
              </span>
              {d.title}
            </li>
          ))}
          {diff.changed.map((c) => (
            <li key={`c-${c.id}`}>
              <span className="mr-2 rounded bg-s-wait/15 px-1.5 text-[11px] text-s-wait">
                Changed
              </span>
              {c.title}: {c.changes.join('; ')}
            </li>
          ))}
          {diff.reopened.map((d) => (
            <li key={`o-${d.id}`}>
              <span className="mr-2 rounded bg-primary/15 px-1.5 text-[11px] text-primary">
                Reopened
              </span>
              {d.title}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

/**
 * Every decision of the spec, behind the asked ones: filtered by who settles it, with the earlier versions to compare.
 * With `reopenable`, a closed ask or agent decision has Reopen, which asks it again in the next round.
 */
export function SpecDecisions({
  runId,
  specRef,
  reopenable,
}: {
  runId: string
  specRef: ArtifactRef | undefined
  reopenable?: string[]
}) {
  const found = useArtifact(runId, 'spec.json', specRef?.version ?? 0, specRef !== undefined)
  const act = useAct(runId)
  const [filter, setFilter] = useState<Filter>('all')
  const spec = parseSpec(found.data?.content)
  if (!specRef || !spec) return null
  const shown = spec.decisions.filter((d) => filter === 'all' || d.tier === filter)
  const count = (id: Filter) =>
    id === 'all' ? spec.decisions.length : spec.decisions.filter((d) => d.tier === id).length
  return (
    <details className="rounded-md border border-border p-3">
      <summary className="cursor-pointer font-medium">
        All decisions ({spec.decisions.length})
      </summary>
      <div className="mt-3 flex flex-col gap-3">
        <div role="group" aria-label="Filter by who settles it" className="flex flex-wrap gap-2">
          {FILTERS.map((f) => (
            <Button
              key={f.id}
              variant={filter === f.id ? 'default' : 'outline'}
              aria-pressed={filter === f.id}
              onClick={() => setFilter(f.id)}
            >
              {f.label} ({count(f.id)})
            </Button>
          ))}
        </div>
        <ul aria-label="Decisions" className="flex flex-col gap-2">
          {shown.map((d) => (
            <Row
              key={d.id}
              decision={d}
              canReopen={reopenable?.includes(d.id) ?? false}
              pending={act.isPending}
              onReopen={() => act.mutate({ action: 'reopen_decisions', reopen: [d.id] })}
            />
          ))}
        </ul>
        {act.isError ? (
          <p role="alert" className="text-s-fail">
            {actionError(act.error)}
          </p>
        ) : null}
        {specRef.version > 1 ? <Compare runId={runId} spec={spec} specRef={specRef} /> : null}
      </div>
    </details>
  )
}
