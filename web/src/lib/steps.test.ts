import { describe, expect, it } from 'vite-plus/test'
import { stepProgress } from './steps'

describe('stepProgress', () => {
  it('says where the run is on its path of seven steps', () => {
    expect(stepProgress('fetch_ticket', 0)).toBe('Step 1 of 7: Fetch ticket')
    expect(stepProgress('approve_plan', 2)).toBe('Step 3 of 7: Approve plan')
    expect(stepProgress('review_mr', 5)).toBe('Step 6 of 7: Review MR')
  })

  it('counts an answer round as the plan step', () => {
    expect(stepProgress('answer', 2)).toBe('Step 2 of 7: Answer')
  })

  it('counts what was done once no step is current', () => {
    expect(stepProgress(null, 7)).toBe('7 of 7 steps done')
    expect(stepProgress(null, 3)).toBe('3 of 7 steps done')
  })
})
