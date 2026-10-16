import type { GateAction, RunState } from './types'

export interface ActionSpec {
  action: GateAction
  label: string
  /** The pre-focused default, so one click moves the run on. */
  primary?: boolean
  /** Opens the feedback dialog instead of acting at once. */
  feedback?: boolean
}

// Only the human gates are actionable in this slice. Every other state offers no actions.
const BY_STATE: Partial<Record<RunState, ActionSpec[]>> = {
  AWAITING_PLAN_APPROVAL: [
    { action: 'approve_plan', label: 'Approve', primary: true },
    { action: 'reject_plan', label: 'Reject', feedback: true },
  ],
  AWAITING_MR_REVIEW: [
    { action: 'approve_mr', label: 'Approve', primary: true },
    { action: 'request_changes', label: 'Request changes', feedback: true },
  ],
}

/** A run can be cancelled whatever it is doing, until it has finished. */
export function canCancel(state: RunState): boolean {
  return !['FAILED', 'CANCELLED', 'COMPLETED', 'UNKNOWN'].includes(state)
}

export function actionsFor(state: RunState): ActionSpec[] {
  return BY_STATE[state] ?? []
}

export const FEEDBACK_CHIPS = ['Too vague', 'Wrong scope', 'Missing tests']
