import type { Step, StepRow } from '@/lib/types'

/** The words a person reads for a step, wherever one is named: the timeline, the run list and failure messages. */
export const STEP_LABELS: Record<Step, string> = {
  fetch_ticket: 'Fetch ticket',
  preflight: 'Preflight',
  prepare: 'Prepare',
  baseline: 'Baseline',
  investigate: 'Investigate',
  approve_investigation: 'Approve investigation',
  shape: 'Shape',
  answer_decisions: 'Answer decisions',
  approve_spec: 'Approve spec',
  plan: 'Plan',
  answer: 'Answer',
  approve_plan: 'Approve plan',
  implement: 'Implement',
  open_mr: 'Open MR',
  watch_ci: 'Watch CI',
  review_mr: 'Review MR',
  comment: 'Comment',
}

// The fixed path of a run. An answer round happens inside the plan slot, so it counts as the plan, the preflight
// check and the commit pin are part of the ticket slot, and watching CI is part of the merge request slot.
const PATH: Step[] = [
  'fetch_ticket',
  'plan',
  'approve_plan',
  'implement',
  'open_mr',
  'review_mr',
  'comment',
]

function slot(step: Step): Step {
  if (step === 'preflight' || step === 'prepare' || step === 'baseline') return 'fetch_ticket'
  // The investigation comes before the plan and is read as part of getting to it.
  if (step === 'investigate' || step === 'approve_investigation') return 'plan'
  // Shaping comes before the plan as well: the approved spec is what the plan is written from.
  if (step === 'shape' || step === 'answer_decisions' || step === 'approve_spec') return 'plan'
  return step === 'answer' ? 'plan' : step === 'watch_ci' ? 'open_mr' : step
}

/** Where a run is on its path, for the one-line summary of the narrow timeline: `Step 3 of 7: Approve plan`. */
export function stepProgress(current: Step | null, finished: number): string {
  if (current === null) return `${Math.min(finished, PATH.length)} of ${PATH.length} steps done`
  const index = PATH.indexOf(slot(current))
  return `Step ${index + 1} of ${PATH.length}: ${STEP_LABELS[current]}`
}

/** Where a run is on its path, for a row of the home page: `Implement, step 4 of 7`. */
export function stepPosition(step: Step): string {
  return `${STEP_LABELS[step]}, step ${PATH.indexOf(slot(step)) + 1} of ${PATH.length}`
}

// Steps where the run waits on a person: a gate, or the answer to a question the agent asked.
export const WAITING: Step[] = [
  'approve_investigation',
  'answer_decisions',
  'approve_spec',
  'approve_plan',
  'review_mr',
  'answer',
]

/** The time the agent worked and the time the run waited on a person, or null when no step has a duration yet. */
export function runTimes(steps: StepRow[]): { workingMs: number; waitingMs: number } | null {
  const timed = steps.filter((row) => row.duration_ms !== null)
  if (timed.length === 0) return null
  const sum = (waiting: boolean) =>
    timed
      .filter((row) => WAITING.includes(row.step) === waiting)
      .reduce((total, row) => total + (row.duration_ms ?? 0), 0)
  return { workingMs: sum(false), waitingMs: sum(true) }
}
