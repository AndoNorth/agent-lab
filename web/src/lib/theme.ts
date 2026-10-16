export type ThemeMode = 'system' | 'dark' | 'light'

const KEY = 'theme-mode'

export function readMode(): ThemeMode {
  try {
    const value = localStorage.getItem(KEY)
    if (value === 'dark' || value === 'light' || value === 'system') return value
  } catch {
    // storage can be unavailable (private windows); fall back to the system mode
  }
  return 'system'
}

export function applyMode(mode: ThemeMode): void {
  try {
    localStorage.setItem(KEY, mode)
  } catch {
    // storage can be unavailable; the mode still applies for this page view
  }
  const light =
    mode === 'light' ||
    (mode === 'system' && (window.matchMedia?.('(prefers-color-scheme: light)').matches ?? false))
  document.documentElement.classList.toggle('light', light)
}

/** Re-applies the system mode when the OS switches between light and dark, so an open page follows it. */
export function followSystem(): void {
  window.matchMedia?.('(prefers-color-scheme: light)').addEventListener?.('change', () => {
    if (readMode() === 'system') applyMode('system')
  })
}
