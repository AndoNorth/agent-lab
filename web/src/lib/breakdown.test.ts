import { describe, expect, it } from 'vite-plus/test'
import { stepRow } from '@/test/fixtures'
import { breakdown, largestSentence } from './breakdown'
import { runTimes } from './steps'

// A run of the mock stack's shape: the plan took the most tokens and the wait at the plan gate the most time.
const rows = [
  stepRow({ step: 'fetch_ticket', duration_ms: 1_000 }),
  stepRow({ step: 'plan', duration_ms: 4_000, tokens: 4_100, cost_usd: 0.04 }),
  stepRow({ step: 'approve_plan', duration_ms: 30_000 }),
  stepRow({ step: 'implement', duration_ms: 5_000, tokens: 3_000, cost_usd: 0.06 }),
  stepRow({ step: 'implement', iteration: 2, duration_ms: 1_000, tokens: 1_900, cost_usd: 0.01 }),
  stepRow({ step: 'review_mr', duration_ms: 9_000 }),
]

describe('breakdown', () => {
  const b = breakdown(rows)!

  it('names the largest step of each bar and its share', () => {
    expect(b.time.largest?.label).toBe('Approve plan')
    expect(b.tokens?.largest?.label).toBe('Implement')
    expect(b.cost?.largest?.label).toBe('Implement')
    expect(largestSentence(b.tokens, 'tokens')).toBe('Implement took 54% of the tokens')
    expect(largestSentence(b.time, 'time')).toBe('Approve plan took 60% of the time')
  })

  it('adds the attempts of one step into one segment', () => {
    expect(b.tokens?.segments.find((s) => s.step === 'implement')?.value).toBe(4_900)
    expect(b.cost?.segments.find((s) => s.step === 'implement')?.value).toBeCloseTo(0.07)
  })

  it("draws the waiting steps apart, and their sum is the header's waiting time", () => {
    const waiting = b.time.segments.filter((s) => s.waiting)
    expect(waiting.map((s) => s.step)).toEqual(['approve_plan', 'review_mr'])
    expect(waiting.reduce((t, s) => t + s.value, 0)).toBe(runTimes(rows)!.waitingMs)
  })

  it('shows no panel before any step has a duration', () => {
    expect(breakdown([stepRow({ step: 'plan', duration_ms: null })])).toBeNull()
  })

  it('shows a partial value as missing, never as zero', () => {
    const partial = breakdown(rows, { cost: true })!
    expect(partial.cost).toBeNull()
    expect(partial.tokens).not.toBeNull()
  })
})
