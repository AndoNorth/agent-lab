import { describe, expect, it } from 'vite-plus/test'
import { formatClock, formatStarted, timeLeft } from './format'

describe('formatClock', () => {
  it('shows hours and minutes without seconds when asked', () => {
    expect(formatClock('2026-10-10T12:05:09Z', false)).toMatch(/^\d{2}:\d{2}$/)
    expect(formatClock('2026-10-10T12:05:09Z')).toMatch(/^\d{2}:\d{2}:\d{2}$/)
  })

  it('hands back a value that is not a time', () => {
    expect(formatClock('soon')).toBe('soon')
  })
})

describe('formatStarted', () => {
  it('is empty without a start, and keeps a value that is not a date', () => {
    expect(formatStarted(null)).toBe('')
    expect(formatStarted('later')).toBe('later')
  })

  it('reads as day, month and time', () => {
    expect(formatStarted('2026-10-16T12:00:00Z')).toMatch(/^\d{1,2} Oct, \d{2}:\d{2}$/)
  })
})

describe('timeLeft', () => {
  it('is seconds, then minutes, then null once passed', () => {
    const now = Date.parse('2026-10-10T12:00:00Z')
    expect(timeLeft('2026-10-10T12:00:45Z', now)).toBe('45s')
    expect(timeLeft('2026-10-10T12:03:05Z', now)).toBe('3 min 5s')
    expect(timeLeft('2026-10-10T11:59:00Z', now)).toBeNull()
  })
})
