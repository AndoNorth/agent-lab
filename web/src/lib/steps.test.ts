import { describe, expect, it } from 'vite-plus/test'
import { stepRow } from '@/test/fixtures'
import { runTimes, stepProgress } from './steps'

describe('stepProgress', () => {
  it('says where the run is on its path of seven steps', () => {
    expect(stepProgress('fetch_ticket', 0)).toBe('Step 1 of 7: Fetch ticket')
    expect(stepProgress('approve_plan', 2)).toBe('Step 3 of 7: Approve plan')
    expect(stepProgress('review_mr', 5)).toBe('Step 6 of 7: Review MR')
  })

  it('counts an answer round as the plan step', () => {
    expect(stepProgress('answer', 2)).toBe('Step 2 of 7: Answer')
  })

  it('counts watching CI as the merge request step', () => {
    expect(stepProgress('watch_ci', 4)).toBe('Step 5 of 7: Watch CI')
  })

  it('counts what was done once no step is current', () => {
    expect(stepProgress(null, 7)).toBe('7 of 7 steps done')
    expect(stepProgress(null, 3)).toBe('3 of 7 steps done')
  })
})

describe('runTimes', () => {
  it('splits the time the agent worked from the time the run waited on a person', () => {
    const steps = [
      stepRow({ step: 'fetch_ticket', duration_ms: 500 }),
      stepRow({ step: 'plan', duration_ms: 4_000 }),
      stepRow({ step: 'answer', duration_ms: 20_000 }),
      stepRow({ step: 'approve_plan', duration_ms: 187_600 }),
      stepRow({ step: 'implement', duration_ms: 60_000 }),
      stepRow({ step: 'review_mr', duration_ms: 30_000 }),
    ]
    expect(runTimes(steps)).toEqual({ workingMs: 64_500, waitingMs: 237_600 })
  })

  it('leaves out a step with no duration yet', () => {
    const steps = [
      stepRow({ step: 'plan', duration_ms: 1_000 }),
      stepRow({ step: 'implement', status: 'running', duration_ms: null }),
    ]
    expect(runTimes(steps)).toEqual({ workingMs: 1_000, waitingMs: 0 })
  })

  it('is null before any step has timed', () => {
    expect(runTimes([stepRow({ duration_ms: null })])).toBeNull()
  })
})
