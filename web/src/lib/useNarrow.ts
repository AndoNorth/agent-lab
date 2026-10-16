import { useSyncExternalStore } from 'react'

// Tailwind's md breakpoint is 768px, and the narrow layout of the spec starts under 720px.
const QUERY = '(max-width: 719px)'

function subscribe(onChange: () => void): () => void {
  const media = window.matchMedia?.(QUERY)
  media?.addEventListener?.('change', onChange)
  return () => media?.removeEventListener?.('change', onChange)
}

/** True on a narrow screen. Without matchMedia (a test, an old browser) the page uses the wide layout. */
export function useNarrow(): boolean {
  return useSyncExternalStore(
    subscribe,
    () => window.matchMedia?.(QUERY).matches ?? false,
    () => false,
  )
}
