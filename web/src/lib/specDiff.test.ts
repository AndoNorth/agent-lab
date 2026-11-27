import { describe, expect, it } from 'vite-plus/test'
import { diffSpec } from './specDiff'

const statuses = (prev: string | null, next: string) =>
  diffSpec(prev, next).units.map((u) => [u.status, u.text.split('\n')[0]])

describe('diffSpec', () => {
  it('marks nothing without an earlier version or when nothing changed', () => {
    const body = '## Goal\n\nShip it.\n'
    expect(diffSpec(null, body).changes).toEqual([])
    expect(diffSpec(body, body).changes).toEqual([])
    expect(diffSpec(body, body).units.every((u) => u.status === 'same')).toBe(true)
  })

  it('marks an added block', () => {
    expect(statuses('## Goal\n\nShip it.\n', '## Goal\n\nShip it.\n\nAlso test it.\n')).toEqual([
      ['same', '## Goal'],
      ['same', 'Ship it.'],
      ['added', 'Also test it.'],
    ])
  })

  it('marks a similar block as edited and underlines the changed words', () => {
    const d = diffSpec(
      'Sign the request body with a shared key.\n',
      'Sign the request body with a rotating key.\n',
    )
    expect(d.units).toHaveLength(1)
    expect(d.units[0].status).toBe('edited')
    expect(d.units[0].text).toBe('Sign the request body with a [rotating](#changed) key.')
  })

  it('does not underline the leading list marker or words that carry markdown syntax', () => {
    const d = diffSpec('1. Sign `body` once now\n', '1. Sign `body` twice now\n')
    expect(d.units[0].text).toBe('1. Sign `body` [twice](#changed) now')
  })

  it('collapses a removed block into one row placed after its old neighbour', () => {
    const d = diffSpec(
      'Keep this one.\n\nDrop. Details follow.\n\nLast line here.\n',
      'Keep this one.\n\nLast line here.\n',
    )
    expect(d.units.map((u) => u.status)).toEqual(['same', 'removed', 'same'])
    expect(d.units[1].summary).toBe('Drop.')
    expect(d.units[1].text).toBe('Drop. Details follow.')
  })

  it('treats a reordered block as removed and added', () => {
    const d = diffSpec('Alpha block.\n\nBeta block.\n', 'Beta block.\n\nAlpha block.\n')
    expect(d.units.map((u) => u.status).sort()).toEqual(['added', 'removed', 'same'])
  })

  it('marks only the changed row of a table and keeps one table unit', () => {
    const prev = '| a | b |\n|---|---|\n| one | 1 |\n| two | 2 | per user |\n'
    const next = '| a | b |\n|---|---|\n| one | 1 |\n| two | 3 | per user |\n'
    const d = diffSpec(prev, next)
    expect(d.units).toHaveLength(1)
    expect(d.units[0].status).toBe('edited')
    expect([...d.units[0].rows]).toEqual([[4, 'edited']])
  })

  it('marks list items one by one', () => {
    const d = diffSpec('- red apple\n- green pear\n', '- red apple\n- green pear\n- yellow plum\n')
    expect([...d.units[0].rows]).toEqual([[3, 'added']])
  })

  it('groups adjacent changes into one change and keeps separate stretches apart', () => {
    const line = (n: string, w: string) => `${n} alpha beta gamma delta ${w}.`
    const prev = [
      line('A', 'one'),
      line('B', 'one'),
      line('C', 'one'),
      line('D', 'one'),
      line('E', 'one'),
    ]
    const next = [
      line('A', 'one'),
      line('B', 'two'),
      line('C', 'two'),
      line('D', 'one'),
      line('E', 'two'),
    ]
    const d = diffSpec(prev.join('\n\n'), next.join('\n\n'))
    expect(d.changes).toEqual([
      { kind: 'edited', from: 1, to: 2 },
      { kind: 'edited', from: 4, to: 4 },
    ])
  })
})
