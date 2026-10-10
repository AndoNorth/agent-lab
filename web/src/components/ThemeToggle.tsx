import { useState } from 'react'
import { applyMode, readMode, type ThemeMode } from '@/lib/theme'
import { Button } from '@/components/ui/button'

const NEXT: Record<ThemeMode, ThemeMode> = { system: 'dark', dark: 'light', light: 'system' }

export function ThemeToggle() {
  const [mode, setMode] = useState<ThemeMode>(readMode)

  return (
    <Button
      variant="ghost"
      aria-label={`Colour mode: ${mode}. Click to change.`}
      onClick={() => {
        const next = NEXT[mode]
        applyMode(next)
        setMode(next)
      }}
    >
      {mode}
    </Button>
  )
}
