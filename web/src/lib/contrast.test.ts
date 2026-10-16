import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vite-plus/test'
import { badgeFor } from './badge'
import type { RunState } from './types'

// The tokens come from the stylesheet itself, so a changed hex is checked without a second copy of the values.
const css = readFileSync(resolve(process.cwd(), 'src/index.css'), 'utf8')

function tokens(selector: string): Record<string, string> {
  const block = css.match(new RegExp(`${selector.replace('.', '\\.')} \\{([^}]*)\\}`))?.[1] ?? ''
  return Object.fromEntries(
    [...block.matchAll(/(--[\w-]+):\s*(#[0-9a-f]{6})/gi)].map((m) => [m[1], m[2]]),
  )
}

const THEMES = { dark: tokens(':root'), light: { ...tokens(':root'), ...tokens('.light') } }

type Rgb = [number, number, number]

function rgb(hex: string): Rgb {
  return [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)) as Rgb
}

function luminance([r, g, b]: Rgb): number {
  const lin = (c: number) => ((c /= 255) <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)
  return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)
}

/** WCAG contrast ratio of two colours. */
function contrast(a: Rgb, b: Rgb): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x)
  return (hi + 0.05) / (lo + 0.05)
}

/** `color-mix(in srgb, fg 12%, bg)`, the tint a badge sits on. */
function mix(fg: Rgb, bg: Rgb, share: number): Rgb {
  return fg.map((c, i) => Math.round(c * share + bg[i]! * (1 - share))) as Rgb
}

const STATES: [RunState, boolean][] = [
  ['RUNNING', false],
  ['RUNNING', true],
  ['AWAITING_ANSWER', false],
  ['AWAITING_PLAN_APPROVAL', false],
  ['AWAITING_MR_REVIEW', false],
  ['PAUSED', false],
  ['BUDGET_EXCEEDED', false],
  ['FAILED', false],
  ['CANCELLED', false],
  ['COMPLETED', false],
  ['UNKNOWN', false],
]

// Badge text is 10.5px, so it needs the 4.5:1 of normal text.
const MIN = 4.5

describe.each(Object.entries(THEMES))('%s theme contrast', (_name, theme) => {
  // Where a badge can sit: the page, a card, and a hovered or muted surface.
  const surfaces = ['--bg', '--card', '--mutbg'] as const

  it.each(STATES)('the %s badge (retrying=%s) is readable on every surface', (state, retrying) => {
    const token = badgeFor(state, retrying).token
    const fg = rgb(theme[token]!)
    for (const surface of surfaces) {
      const tint = mix(fg, rgb(theme[surface]!), 0.12)
      expect(contrast(fg, tint), `${token} on ${surface}`).toBeGreaterThanOrEqual(MIN)
    }
  })

  it.each([
    '--s-run',
    '--s-wait',
    '--s-pause',
    '--s-retry',
    '--s-budget',
    '--s-fail',
    '--s-cancel',
    '--s-done',
  ])('%s reads as plain text on a card', (token) => {
    expect(contrast(rgb(theme[token]!), rgb(theme['--card']!))).toBeGreaterThanOrEqual(MIN)
  })

  it('body, muted and primary text are readable', () => {
    for (const surface of surfaces) {
      expect(
        contrast(rgb(theme['--fg']!), rgb(theme[surface]!)),
        `fg on ${surface}`,
      ).toBeGreaterThanOrEqual(MIN)
      expect(
        contrast(rgb(theme['--mut']!), rgb(theme[surface]!)),
        `mut on ${surface}`,
      ).toBeGreaterThanOrEqual(MIN)
    }
    expect(
      contrast(rgb(theme['--pri']!), rgb(theme['--card']!)),
      'primary text',
    ).toBeGreaterThanOrEqual(MIN)
    expect(
      contrast(rgb(theme['--prifg']!), rgb(theme['--pri']!)),
      'primary button',
    ).toBeGreaterThanOrEqual(MIN)
  })
})

describe('tokens', () => {
  it('both themes define every colour', () => {
    expect(Object.keys(THEMES.light).sort()).toEqual(Object.keys(THEMES.dark).sort())
    expect(Object.keys(THEMES.dark)).toContain('--s-done')
  })
})
