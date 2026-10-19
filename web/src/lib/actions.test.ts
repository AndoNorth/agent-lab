import { describe, expect, it } from 'vite-plus/test'
import { actionsFor, canCancel } from '@/lib/actions'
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
