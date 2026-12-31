import { describe, expect, it } from 'vite-plus/test'
import { compareSpecs } from './specCompare'
import type { SpecDecision, SpecFile } from './types'

// Intent: speccing story 5, the compare view shows two versions' decisions added, removed, changed and reopened.
const options = [
  { id: 'per-run', label: 'Per run' },
  { id: 'per-hook', label: 'Per hook' },
]

function decision(over: Partial<SpecDecision> & Pick<SpecDecision, 'id'>): SpecDecision {
  return { title: `Decision ${over.id}`, tier: 'ask', status: 'open', score: 40, ...over }
}

describe('compareSpecs', () => {
  it('names what a version added, removed, changed and reopened', () => {
    const v1: SpecFile = {
      version: 1,
      decisions: [
        decision({ id: 'd1', title: 'Where the retry budget is counted', options }),
        decision({ id: 'd2', tier: 'agent', status: 'closed', answer: 'one-line', score: 3 }),
        decision({ id: 'd3', status: 'closed', answer: 'per-run', options, reopens: 0 }),
      ],
    }
    const v2: SpecFile = {
      version: 2,
      parent: 1,
      decisions: [
        decision({
          id: 'd1',
          title: 'Where the retry budget is counted',
          options,
          status: 'closed',
          answer: 'per-hook',
        }),
        decision({ id: 'd3', status: 'open', answer: null, options, reopens: 1 }),
        decision({ id: 'd4', title: 'Log format', tier: 'agent', status: 'closed' }),
      ],
    }

    const diff = compareSpecs(v1, v2)

    expect(diff.added.map((d) => d.id)).toEqual(['d4'])
    expect(diff.removed.map((d) => d.id)).toEqual(['d2'])
    expect(diff.changed).toEqual([
      {
        id: 'd1',
        title: 'Where the retry budget is counted',
        changes: ['status open to closed', 'answer no answer to Per hook'],
      },
      {
        id: 'd3',
        title: 'Decision d3',
        changes: ['status closed to open', 'answer Per run to no answer'],
      },
    ])
    expect(diff.reopened.map((d) => d.id)).toEqual(['d3'])
  })

  it('finds nothing between a version and itself', () => {
    const v: SpecFile = { version: 1, decisions: [decision({ id: 'd1' })] }
    expect(compareSpecs(v, v)).toEqual({ added: [], removed: [], changed: [], reopened: [] })
  })
})
