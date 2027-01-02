import { STEP_LABELS, WAITING } from './steps'
import type { Step } from './types'

/** The fields of a step row that both the run view and the metrics answer carry. */
export interface BreakdownRow {
  step: Step
  duration_ms: number | null
  tokens: number
  cost_usd: number
}

export interface Segment {
  step: Step
  label: string
  value: number
  /** Share of the bar's total, 0 to 100. */
  share: number
  waiting: boolean
}

export interface Bar {
  total: number
  segments: Segment[]
  /** The segment with the most, or null when the bar has no total. */
  largest: Segment | null
}

export interface Breakdown {
  time: Bar
  /** Null, like `cost`, when the answer marks the value partial. */
  tokens: Bar | null
  /** Null when the cost is marked partial: the bar is then missing, never zeros. */
  cost: Bar | null
}

function bar(rows: BreakdownRow[], pick: (row: BreakdownRow) => number): Bar {
  // An answer round and a rerun are the same step to a person, so a step's attempts add up into one segment.
  const byStep = new Map<Step, number>()
  for (const row of rows) {
    const value = pick(row)
    if (value > 0) byStep.set(row.step, (byStep.get(row.step) ?? 0) + value)
  }
  const total = [...byStep.values()].reduce((a, b) => a + b, 0)
  const segments = [...byStep].map(([step, value]) => ({
    step,
    label: STEP_LABELS[step],
    value,
    share: (value / total) * 100,
    waiting: WAITING.includes(step),
  }))
  // Steps stay in run order: a tie for the largest goes to the earlier step.
  const largest = segments.reduce<Segment | null>(
    (best, s) => (best === null || s.value > best.value ? s : best),
    null,
  )
  return { total, segments, largest }
}

/**
 * Where a run's time, tokens and cost went, by step. Null when no step has a duration yet, as the header's
 * working and waiting split is. `partial` carries the metrics answer's marks that some step has no tokens or no cost.
 */
export function breakdown(
  rows: BreakdownRow[],
  partial: { tokens?: boolean; cost?: boolean } = {},
): Breakdown | null {
  if (!rows.some((row) => row.duration_ms !== null)) return null
  return {
    time: bar(rows, (row) => row.duration_ms ?? 0),
    tokens: partial.tokens ? null : bar(rows, (row) => row.tokens),
    cost: partial.cost ? null : bar(rows, (row) => row.cost_usd),
  }
}

/** `Plan took 41% of the tokens`, or null when the bar has nothing in it. */
export function largestSentence(bar: Bar | null, noun: string): string | null {
  if (!bar?.largest) return null
  return `${bar.largest.label} took ${Math.round(bar.largest.share)}% of the ${noun}`
}
