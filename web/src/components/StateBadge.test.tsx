import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vite-plus/test'
import type { RunState } from '@/lib/types'
import { badgeFor } from '@/lib/badge'
import { StateBadge } from './StateBadge'

describe('badgeFor', () => {
  it.each<[RunState, boolean, string, string]>([
    ['RUNNING', false, 'Running', '--s-run'],
    ['RUNNING', true, 'Retrying', '--s-retry'],
    ['AWAITING_ANSWER', false, 'Waiting for your answer', '--s-wait'],
    ['AWAITING_PLAN_APPROVAL', false, 'Waiting for approval', '--s-wait'],
    ['AWAITING_MR_REVIEW', false, 'Waiting for approval', '--s-wait'],
    ['PAUSED', false, 'Paused', '--s-pause'],
    ['BUDGET_EXCEEDED', false, 'Budget exceeded', '--s-budget'],
    ['FAILED', false, 'Failed', '--s-fail'],
    ['CANCELLED', false, 'Cancelled', '--s-cancel'],
    ['COMPLETED', false, 'Completed', '--s-done'],
    ['UNKNOWN', false, 'Offline', '--s-cancel'],
  ])('%s (retrying=%s) is %s using %s', (state, retrying, label, token) => {
    const spec = badgeFor(state, retrying)

    expect(spec.label).toBe(label)
    expect(spec.token).toBe(token)
  })
})

describe('StateBadge', () => {
  it('renders the label as text, so colour is never the only signal', () => {
    render(<StateBadge state="FAILED" />)

    expect(screen.getByText('Failed')).toBeInTheDocument()
  })

  it('only shows Retrying for a running run', () => {
    render(<StateBadge state="COMPLETED" retrying />)

    expect(screen.getByText('Completed')).toBeInTheDocument()
    expect(screen.queryByText('Retrying')).not.toBeInTheDocument()
  })
})
