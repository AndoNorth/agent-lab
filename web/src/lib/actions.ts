import { ApiError, errorMessage } from './api'
import type { Gate, GateAction, RunState } from './types'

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

/**
 * The gate's actions that the engine will still take. After the last rework the findings or spec can only be
 * approved, and a spec with problems in its factory block cannot be approved, so the run page hides those buttons.
 */
export function gateActionsFor(state: RunState, gate: Gate | null): ActionSpec[] {
  return actionsFor(state).filter(
    (spec) =>
      !(
        spec.action === 'request_changes' &&
        gate?.kind === 'investigation' &&
        gate.reworks_left === 0
      ) &&
      !(spec.action === 'request_changes' && gate?.kind === 'spec' && gate.revisions_left === 0) &&
      !(spec.action === 'approve_spec' && gate?.kind === 'spec' && gate.problems.length > 0),
  )
}

/** What a gate state waits for, in the words of a heading. */
export function waitingOnWhat(state: RunState): string {
  return state === 'AWAITING_INVESTIGATION_APPROVAL'
    ? 'investigation'
    : state === 'AWAITING_SPEC_APPROVAL'
      ? 'spec'
      : state === 'AWAITING_PLAN_APPROVAL'
        ? 'plan'
        : 'merge request'
}

/** The kind of gate an approval action reads, so a peek can tell its own gate from the next one. */
export const GATE_OF_APPROVAL: Partial<Record<GateAction, Gate['kind']>> = {
  approve_investigation: 'investigation',
  approve_spec: 'spec',
  approve_plan: 'plan',
  approve_mr: 'mr',
}

/** What pressing a button on a board card does. Nothing here approves or starts with the press itself. */
export type CardAction =
  | { kind: 'start'; label: string }
  /** Opens the side panel with the gate's content and a pre-focused action. */
  | { kind: 'peek'; label: string; action: GateAction }
  | { kind: 'feedback'; label: string; action: GateAction }
  | { kind: 'answer'; label: string }
  | { kind: 'act'; label: string; action: GateAction }
  /** Asks once, then cancels. */
  | { kind: 'cancel'; label: string }
  | { kind: 'extend'; label: string }

/**
 * The buttons of a board card, from the design's table (docs/system-design/ops-ui.md, "The actions on a card").
 * The gate states take theirs from `actionsFor`, so a card and the run page never disagree about a gate. A state
 * with no run (`null`) is a Ready issue.
 */
export function cardActionsFor(state: RunState | null): CardAction[] {
  if (state === null) return [{ kind: 'start', label: 'Start' }]
  const cancel: CardAction = { kind: 'cancel', label: 'Cancel' }
  switch (state) {
    case 'RUNNING':
      return [{ kind: 'act', label: 'Pause', action: 'pause' }, cancel]
    case 'PAUSED':
      return [{ kind: 'act', label: 'Resume', action: 'resume' }, cancel]
    case 'AWAITING_ANSWER':
    case 'AWAITING_DECISIONS':
      return [{ kind: 'answer', label: 'Answer' }]
    case 'BUDGET_EXCEEDED':
      return [{ kind: 'extend', label: 'Extend budget' }, cancel]
    case 'FAILED':
      return [{ kind: 'act', label: 'Restart', action: 'restart' }, cancel]
    case 'UNKNOWN':
    case 'COMPLETED':
    case 'CANCELLED':
      return []
    default:
      return actionsFor(state).map((spec) =>
        spec.feedback
          ? { kind: 'feedback', label: spec.label, action: spec.action }
          : { kind: 'peek', label: spec.label, action: spec.action },
      )
  }
}

/** The wording of the feedback dialog for a gate, shared by the run page and the board. */
export function feedbackCopy(
  state: RunState,
  action: GateAction,
): { title: string; submitLabel: string } {
  if (state === 'AWAITING_SPEC_APPROVAL')
    return { title: 'Send the spec back', submitLabel: 'Send and revise the spec' }
  if (state === 'AWAITING_INVESTIGATION_APPROVAL')
    return { title: 'Send the findings back', submitLabel: 'Send and investigate again' }
  if (action === 'reject_plan') return { title: 'Reject the plan', submitLabel: 'Send and re-plan' }
  return { title: 'Request changes', submitLabel: 'Send and rework' }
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
