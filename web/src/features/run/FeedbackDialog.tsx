import { useEffect, useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import { FEEDBACK_CHIPS } from '@/lib/actions'

interface Props {
  title: string
  submitLabel: string
  pending: boolean
  error: string | null
  onSubmit: (feedback: string) => void
  onCancel: () => void
}

export function FeedbackDialog({ title, submitLabel, pending, error, onSubmit, onCancel }: Props) {
  const [text, setText] = useState('')
  const field = useRef<HTMLTextAreaElement>(null)
  const canSend = text.trim() !== '' && !pending

  useEffect(() => {
    field.current?.focus()
  }, [])

  // A chip fills the box; a custom reason typed first is kept and the chip is added after it.
  function pick(chip: string) {
    const current = text.trim()
    setText(current === '' || FEEDBACK_CHIPS.includes(current) ? chip : `${current}. ${chip}`)
    field.current?.focus()
  }

  return (
    <div
      className="fixed inset-0 z-10 flex items-start justify-center bg-black/60 p-6 pt-24"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onCancel()
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="feedback-title"
        className="flex w-full max-w-md flex-col gap-3 rounded-lg border border-border bg-card p-4"
        onKeyDown={(event) => {
          if (event.key === 'Escape') onCancel()
        }}
      >
        <h2 id="feedback-title" className="text-[15px] font-bold">
          {title}
        </h2>
        <div className="flex flex-wrap gap-1.5" role="group" aria-label="Quick reasons">
          {FEEDBACK_CHIPS.map((chip) => (
            <button
              key={chip}
              type="button"
              onClick={() => pick(chip)}
              className="rounded-md border border-border bg-muted px-2 py-1 text-[11px] hover:border-primary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
            >
              {chip}
            </button>
          ))}
        </div>
        <label className="flex flex-col gap-1">
          <span className="label">Feedback</span>
          <textarea
            ref={field}
            value={text}
            onChange={(event) => setText(event.target.value)}
            rows={4}
            maxLength={2000}
            className="rounded-md border border-border bg-background p-2 focus-visible:outline-2 focus-visible:outline-ring"
          />
        </label>
        {error ? (
          <p role="alert" className="text-s-fail">
            {error}
          </p>
        ) : null}
        <div className="flex justify-end gap-2">
          <Button variant="outline" onClick={onCancel} disabled={pending}>
            Cancel
          </Button>
          <Button onClick={() => onSubmit(text.trim())} disabled={!canSend}>
            {pending ? 'Sending...' : submitLabel}
          </Button>
        </div>
      </div>
    </div>
  )
}
