import { describe, expect, it } from 'vite-plus/test'
import { changedHeadings, splitSections } from './specSections'

const v1 = '## Goal\n\nShip it.\n\n## Scope\n\nOne file.\n'

describe('splitSections', () => {
  it('splits at ## headings and keeps text before the first one', () => {
    const parts = splitSections('Intro\n\n## Goal\n\nShip it.\n\n### Detail\n\nx')
    expect(parts.map((p) => p.heading)).toEqual(['', 'Goal'])
    expect(parts[1].text).toContain('### Detail')
  })

  it('does not split at a heading inside a code fence', () => {
    const parts = splitSections('## A\n\n```\n## not a heading\n```\n')
    expect(parts.map((p) => p.heading)).toEqual(['A'])
  })
})

describe('changedHeadings', () => {
  it('marks nothing when there is no earlier version', () => {
    expect(changedHeadings(null, v1).size).toBe(0)
  })

  it('marks an edited section and a new one, not an unchanged one', () => {
    const v2 = '## Goal\n\nShip it.\n\n## Scope\n\nTwo files.\n\n## Rollback\n\nRevert.\n'
    expect([...changedHeadings(v1, v2)]).toEqual(['Scope', 'Rollback'])
  })
})
