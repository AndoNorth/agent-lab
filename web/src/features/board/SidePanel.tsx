import { useEffect, useRef } from 'react'
import { Button } from '@/components/ui/button'

/** A panel at the edge of the board, so the board stays in view behind it. Escape and Close return focus to the button that opened it. */
export function SidePanel({
  title,
  onClose,
  children,
}: {
  title: string
  onClose: () => void
  children: React.ReactNode
}) {
  const opener = useRef<Element | null>(document.activeElement)
  const panel = useRef<HTMLElement>(null)
  useEffect(() => {
    // Focus moves in unless a child, such as the peek's Approve, has already taken it, so Escape works at once.
    if (!panel.current?.contains(document.activeElement)) panel.current?.focus()
    const previous = opener.current
    return () => {
      if (previous instanceof HTMLElement) previous.focus()
    }
  }, [])
  return (
    <aside
      ref={panel}
      tabIndex={-1}
      role="dialog"
      aria-label={title}
      className="fixed inset-y-0 right-0 z-10 flex w-full max-w-lg flex-col gap-3 overflow-auto outline-none border-l border-border bg-card p-4 shadow-lg"
      onKeyDown={(event) => {
        if (event.key === 'Escape') onClose()
      }}
    >
      <div className="flex items-center justify-between gap-3">
        <h2 className="text-[15px] font-bold">{title}</h2>
        <Button variant="outline" onClick={onClose}>
          Close
        </Button>
      </div>
      {children}
    </aside>
  )
}
