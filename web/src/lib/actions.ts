import { ApiError, errorMessage } from './api'
import type { GateAction, RunState } from './types'

export interface ActionSpec {
  action: GateAction
  label: string
  /** The pre-focused default, so one click moves the run on. */
  primary?: boolean
  /** Opens the feedback dialog instead of acting at once. */
  feedback?: boolean
}

// The human gates and a failed run are actionable here. The other waiting states have their own panels.
const BY_STATE: Partial<Record<RunState, ActionSpec[]>> = {
  AWAITING_INVESTIGATION_APPROVAL: [
    { action: 'approve_investigation', label: 'Approve', primary: true },
    { action: 'request_changes', label: 'Send back', feedback: true },
  ],
  AWAITING_SPEC_APPROVAL: [
    { action: 'approve_spec', label: 'Approve spec', primary: true },
    { action: 'request_changes', label: 'Send back', feedback: true },
  ],
  AWAITING_PLAN_APPROVAL: [
    { action: 'approve_plan', label: 'Approve', primary: true },
    { action: 'reject_plan', label: 'Reject', feedback: true },
  ],
  AWAITING_MR_REVIEW: [
    { action: 'approve_mr', label: 'Approve', primary: true },
    { action: 'request_changes', label: 'Request changes', feedback: true },
  ],
  FAILED: [
    { action: 'restart', label: 'Restart', primary: true },
    { action: 'cancel', label: 'Cancel' },
  ],
}

/** A run can be cancelled whatever it is doing, until it has finished. A failed run has its own Cancel in the action panel. */
export function canCancel(state: RunState): boolean {
  return !['FAILED', 'CANCELLED', 'COMPLETED', 'UNKNOWN'].includes(state)
}

export function actionsFor(state: RunState): ActionSpec[] {
  return BY_STATE[state] ?? []
}

export const FEEDBACK_CHIPS = ['Too vague', 'Wrong scope', 'Missing tests']

/** The answer that hands a question back to the agent. */
export const BEST_JUDGEMENT = 'Use your best judgement'

export function actionError(error: unknown): string {
  if (error instanceof ApiError && error.status === 409) {
    if ((error.body as { error?: string } | null)?.error === 'rate_limited') {
      return 'The shared inference limit has not reset yet, so the run cannot resume. Try again when the timer ends.'
    }
    const state = (error.body as { state?: string } | null)?.state
    return `That action no longer applies${state ? ` (the run is ${state.toLowerCase().replaceAll('_', ' ')})` : ''}. The page is refreshing.`
  }
  return `Could not send the action: ${errorMessage(error)}`
}
