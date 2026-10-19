import type { Step } from '@/lib/types'

/** The words a person reads for a step, wherever one is named: the timeline, the run list and failure messages. */
export const STEP_LABELS: Record<Step, string> = {
  fetch_ticket: 'Fetch ticket',
  plan: 'Plan',
  answer: 'Answer',
  approve_plan: 'Approve plan',
  implement: 'Implement',
  open_mr: 'Open MR',
  review_mr: 'Review MR',
  comment: 'Comment',
}

// The fixed path of a run. An answer round happens inside the plan slot, so it counts as the plan.
const PATH: Step[] = [
  'fetch_ticket',
  'plan',
  'approve_plan',
  'implement',
  'open_mr',
  'review_mr',
  'comment',
]

/** Where a run is on its path, for the one-line summary of the narrow timeline: `Step 3 of 7: Approve plan`. */
export function stepProgress(current: Step | null, finished: number): string {
  if (current === null) return `${Math.min(finished, PATH.length)} of ${PATH.length} steps done`
  const index = PATH.indexOf(current === 'answer' ? 'plan' : current)
  return `Step ${index + 1} of ${PATH.length}: ${STEP_LABELS[current]}`
}

/** Where a run is on its path, for a row of the home page: `Implement, step 4 of 7`. */
export function stepPosition(step: Step): string {
  return `${STEP_LABELS[step]}, step ${PATH.indexOf(step === 'answer' ? 'plan' : step) + 1} of ${PATH.length}`
}
