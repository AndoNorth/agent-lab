import { afterEach, beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { applyMode, readMode } from './theme'

function mockPrefersLight(light: boolean) {
  vi.stubGlobal('matchMedia', () => ({ matches: light }))
}

afterEach(() => vi.unstubAllGlobals())

beforeEach(() => {
  localStorage.clear()
  document.documentElement.classList.remove('light')
})

describe('theme', () => {
  it('defaults to system', () => {
    expect(readMode()).toBe('system')
  })

  it('light adds the light class and dark removes it', () => {
    applyMode('light')
    expect(document.documentElement.classList.contains('light')).toBe(true)

    applyMode('dark')
    expect(document.documentElement.classList.contains('light')).toBe(false)
  })

  it('system follows the OS preference', () => {
    mockPrefersLight(true)
    applyMode('system')
    expect(document.documentElement.classList.contains('light')).toBe(true)

    mockPrefersLight(false)
    applyMode('system')
    expect(document.documentElement.classList.contains('light')).toBe(false)
  })

  it('stays dark without throwing when matchMedia is missing', () => {
    vi.stubGlobal('matchMedia', undefined)

    expect(() => applyMode('system')).not.toThrow()
    expect(document.documentElement.classList.contains('light')).toBe(false)
  })

  it('remembers the chosen mode', () => {
    applyMode('light')

    expect(readMode()).toBe('light')
  })
})
