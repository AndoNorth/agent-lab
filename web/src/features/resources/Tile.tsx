import type { ReactNode } from 'react'

/** One figure with its label. `note` explains a gap or a partial value, and a missing value never draws as zero. */
export function Tile({
  label,
  value,
  detail,
  note,
}: {
  label: string
  value: string | null
  detail?: ReactNode
  note?: string | null
}) {
  return (
    <div className="flex h-full min-w-0 flex-col gap-1 rounded-md border border-border bg-card px-3 py-2.5">
      <span className="text-[11px] font-bold uppercase tracking-[0.04em] text-muted-foreground">
        {label}
      </span>
      <span className="text-[20px] font-bold leading-tight">{value ?? 'No data'}</span>
      {detail ? <span className="text-[11px]">{detail}</span> : null}
      {note ? <span className="text-[11px] text-muted-foreground">{note}</span> : null}
    </div>
  )
}
