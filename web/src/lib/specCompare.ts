import type { SpecDecision, SpecFile } from './types'

export interface DecisionChange {
  id: string
  title: string
  /** What differs, one phrase for each thing that changed. */
  changes: string[]
}

export interface SpecComparison {
  added: SpecDecision[]
  removed: SpecDecision[]
  changed: DecisionChange[]
  /** Decisions a person reopened between the two versions. */
  reopened: SpecDecision[]
}

function answerOf(d: SpecDecision): string {
  const option = d.options?.find((o) => o.id === d.answer)
  return d.answer ? (option?.label ?? d.answer) : 'no answer'
}

/** What a later version of the spec added, removed, changed in tier, status or answer, and reopened. */
export function compareSpecs(from: SpecFile, to: SpecFile): SpecComparison {
  const before = new Map(from.decisions.map((d) => [d.id, d]))
  const after = new Map(to.decisions.map((d) => [d.id, d]))
  const changed: DecisionChange[] = []
  const reopened: SpecDecision[] = []
  for (const d of to.decisions) {
    const old = before.get(d.id)
    if (!old) continue
    const changes: string[] = []
    if (old.tier !== d.tier) changes.push(`tier ${old.tier} to ${d.tier}`)
    if (old.status !== d.status) changes.push(`status ${old.status} to ${d.status}`)
    if (old.answer !== d.answer) changes.push(`answer ${answerOf(old)} to ${answerOf(d)}`)
    if (changes.length > 0) changed.push({ id: d.id, title: d.title, changes })
    if ((d.reopens ?? 0) > (old.reopens ?? 0)) reopened.push(d)
  }
  return {
    added: to.decisions.filter((d) => !before.has(d.id)),
    removed: from.decisions.filter((d) => !after.has(d.id)),
    changed,
    reopened,
  }
}
