import { describe, expect, it } from 'vite-plus/test'
import { actionsFor, canCancel, cardActionsFor, gateActionsFor } from '@/lib/actions'
import type { RunState } from '@/lib/types'

describe('actionsFor', () => {
  it('offers Approve (the default) and Reject at the plan gate', () => {
    expect(actionsFor('AWAITING_PLAN_APPROVAL')).toEqual([
      { action: 'approve_plan', label: 'Approve', primary: true },
      { action: 'reject_plan', label: 'Reject', feedback: true },
    ])
  })

  it('offers Approve (the default) and Request changes at the MR gate', () => {
    expect(actionsFor('AWAITING_MR_REVIEW')).toEqual([
      { action: 'approve_mr', label: 'Approve', primary: true },
      { action: 'request_changes', label: 'Request changes', feedback: true },
    ])
  })

  it('offers Restart (the default) and Cancel for a failed run', () => {
    expect(actionsFor('FAILED')).toEqual([
      { action: 'restart', label: 'Restart', primary: true },
      { action: 'cancel', label: 'Cancel' },
    ])
  })

  it.each<RunState>(['RUNNING', 'PAUSED', 'BUDGET_EXCEEDED', 'CANCELLED', 'COMPLETED', 'UNKNOWN'])(
    'offers nothing in %s',
    (state) => {
      expect(actionsFor(state)).toEqual([])
    },
  )

  it('has exactly one primary action per gate', () => {
    for (const state of ['AWAITING_PLAN_APPROVAL', 'AWAITING_MR_REVIEW', 'FAILED'] as const) {
      expect(actionsFor(state).filter((a) => a.primary)).toHaveLength(1)
    }
  })
})

describe('canCancel', () => {
  it.each<RunState>([
    'RUNNING',
    'AWAITING_PLAN_APPROVAL',
    'AWAITING_MR_REVIEW',
    'PAUSED',
    'BUDGET_EXCEEDED',
  ])('is true in %s', (state) => {
    expect(canCancel(state)).toBe(true)
  })

  it.each<RunState>(['FAILED', 'CANCELLED', 'COMPLETED', 'UNKNOWN'])('is false in %s', (state) => {
    expect(canCancel(state)).toBe(false)
  })
})

// The design's table (docs/system-design/ops-ui.md, "The actions on a card"), typed out state by state as kind:label.
const CARD: Record<RunState, string[]> = {
  RUNNING: ['act:Pause', 'cancel:Cancel'],
  PAUSED: ['act:Resume', 'cancel:Cancel'],
  UNKNOWN: [],
  AWAITING_ANSWER: ['answer:Answer'],
  AWAITING_DECISIONS: ['answer:Answer'],
  AWAITING_INVESTIGATION_APPROVAL: ['peek:Approve', 'feedback:Send back'],
  AWAITING_SPEC_APPROVAL: ['peek:Approve spec', 'feedback:Send back'],
  AWAITING_PLAN_APPROVAL: ['peek:Approve', 'feedback:Reject'],
  BUDGET_EXCEEDED: ['extend:Extend budget', 'cancel:Cancel'],
  FAILED: ['act:Restart', 'cancel:Cancel'],
  AWAITING_MR_REVIEW: ['peek:Approve', 'feedback:Request changes'],
  COMPLETED: [],
  CANCELLED: [],
}

describe('cardActionsFor', () => {
  it.each(Object.entries(CARD))('shows on a %s card: %j', (state, expected) => {
    expect(cardActionsFor(state as RunState).map((a) => `${a.kind}:${a.label}`)).toEqual(expected)
  })

  it('shows Start on a Ready card, which has no run', () => {
    expect(cardActionsFor(null).map((a) => `${a.kind}:${a.label}`)).toEqual(['start:Start'])
  })

  it('never lets one press approve: an approval opens a peek and the gate actions keep their run page actions', () => {
    for (const state of Object.keys(CARD) as RunState[]) {
      for (const action of cardActionsFor(state)) {
        if (action.kind === 'peek') expect(action.action).toMatch(/^approve_/)
        if (action.kind === 'act') expect(action.action).not.toMatch(/^approve_/)
      }
    }
  })
})

describe('gateActionsFor', () => {
  it('hides Send back once the spec has no revisions left, as the run page does', () => {
    const gate = {
      kind: 'spec',
      open: [],
      revisions_left: 0,
      problems: [],
      overlaps: [],
      artifacts: [],
    } as const
    expect(gateActionsFor('AWAITING_SPEC_APPROVAL', gate).map((a) => a.action)).toEqual([
      'approve_spec',
    ])
  })

  it('hides Approve spec while the factory block has problems', () => {
    const gate = {
      kind: 'spec',
      open: [],
      revisions_left: 2,
      problems: ['no domains'],
      overlaps: [],
      artifacts: [],
    } as const
    expect(gateActionsFor('AWAITING_SPEC_APPROVAL', gate).map((a) => a.action)).toEqual([
      'request_changes',
    ])
  })

  it('hides Send back once the investigation has no reworks left', () => {
    const gate = {
      kind: 'investigation',
      artifact: { name: 'i.md', version: 1, sha256: 'x' },
      reworks_left: 0,
    } as const
    expect(gateActionsFor('AWAITING_INVESTIGATION_APPROVAL', gate).map((a) => a.action)).toEqual([
      'approve_investigation',
    ])
  })
})
