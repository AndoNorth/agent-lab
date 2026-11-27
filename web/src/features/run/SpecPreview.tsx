import { useCallback, useEffect, useMemo, useLayoutEffect, useRef, useState } from 'react'
import { Markdown } from '@/components/Markdown'
import { splitFrontMatter } from '@/lib/frontMatter'
import { useArtifact } from '@/lib/queries'
import { diffSpec, type ChangeKind, type DiffUnit } from '@/lib/specDiff'

const BAR: Record<'added' | 'edited', string> = {
  added: 'shadow-[inset_2px_0_0_0_var(--s-done)]',
  edited: 'shadow-[inset_2px_0_0_0_var(--s-wait)]',
}
const TEXT: Record<ChangeKind, string> = {
  added: 'bg-s-done/15 text-s-done',
  edited: 'bg-s-wait/15 text-s-wait',
  removed: 'bg-s-pause/15 text-s-pause',
}
const TICK: Record<ChangeKind, string> = {
  added: 'bg-s-done',
  edited: 'bg-s-wait',
  removed: 'bg-s-pause',
}
const LABEL: Record<ChangeKind, string> = { added: 'Added', edited: 'Edited', removed: 'Removed' }
const GLYPH: Record<ChangeKind, string> = { added: '+', edited: '~', removed: '-' }

/** Left bar for one list item or table row. A table cell takes a thick left border, a list item a thin one. */
const ROW_BAR: Record<'added' | 'edited', string> = {
  added:
    'pl-2 shadow-[inset_2px_0_0_0_var(--s-done)] [&>td:first-child]:shadow-[inset_3px_0_0_0_var(--s-done)]',
  edited:
    'pl-2 shadow-[inset_2px_0_0_0_var(--s-wait)] [&>td:first-child]:shadow-[inset_3px_0_0_0_var(--s-wait)]',
}

function RemovedRow({ unit }: { unit: DiffUnit }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="pl-[calc(0.75rem+2px)] shadow-[inset_2px_0_0_0_var(--s-pause)] text-[13px] text-muted-foreground">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="flex w-full items-baseline gap-2 text-left hover:text-foreground"
      >
        <span className={`shrink-0 rounded px-1.5 text-[11px] ${TEXT.removed}`}>Removed</span>
        <span className={open ? '' : 'truncate'}>... removed: {unit.summary}</span>
      </button>
      {open ? (
        <div className="mt-1 opacity-80">
          <Markdown>{unit.text}</Markdown>
        </div>
      ) : null}
    </div>
  )
}

/** A list or table with only some rows changed marks those rows, not the whole block. */
const marksRows = (unit: DiffUnit) => unit.status === 'edited' && unit.rows.size > 0

interface Tick {
  top: number
  height: number
}

/** The draft spec as markdown. What changed since the version before it is marked in the text and on the scroll edge. */
export function SpecPreview({ runId, version }: { runId: string; version: number }) {
  const current = useArtifact(runId, 'spec.md', version)
  const earlier = useArtifact(runId, 'spec.md', version - 1, version > 1)
  const scroller = useRef<HTMLDivElement>(null)
  const content = useRef<HTMLDivElement>(null)
  const [ticks, setTicks] = useState<Tick[]>([])

  const body = current.data ? splitFrontMatter(current.data.content).body : null
  const before = version > 1 && earlier.data ? splitFrontMatter(earlier.data.content).body : null
  const diff = useMemo(() => (body === null ? null : diffSpec(before, body)), [body, before])

  // Each change group is placed along the whole spec, so the strip is a map of the scroll height.
  const measure = useCallback(() => {
    const box = content.current
    if (!box || !diff) return
    const total = box.offsetHeight || 1
    const at = (index: number) => box.querySelector<HTMLElement>(`[data-unit="${index}"]`)
    setTicks(
      diff.changes.map((change) => {
        const first = at(change.from)
        const last = at(change.to)
        const top = first?.offsetTop ?? 0
        const bottom = last ? last.offsetTop + last.offsetHeight : top
        return { top: top / total, height: (bottom - top) / total }
      }),
    )
  }, [diff])
  const hasDiff = diff !== null
  useLayoutEffect(measure, [measure])
  useEffect(() => {
    const box = content.current
    if (!box || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(measure)
    observer.observe(box)
    return () => observer.disconnect()
  }, [measure, hasDiff])

  if (current.isError) {
    return (
      <p role="alert" className="text-s-fail">
        The draft spec could not be loaded. Reload the page to try again.
      </p>
    )
  }
  if (!diff) return <p className="text-muted-foreground">Loading the draft spec...</p>

  const jump = (from: number) => {
    const target = content.current?.querySelector<HTMLElement>(`[data-unit="${from}"]`)
    if (target && scroller.current)
      scroller.current.scrollTo?.({ top: Math.max(target.offsetTop - 12, 0), behavior: 'smooth' })
  }

  return (
    <div aria-label="Draft spec" className="flex flex-col gap-1">
      <p className="text-[11px] text-muted-foreground">
        Draft spec, version {version}
        {before !== null
          ? diff.changes.length
            ? `, ${diff.changes.length} ${diff.changes.length === 1 ? 'change' : 'changes'} since version ${version - 1}`
            : `, no changes since version ${version - 1}`
          : ''}
      </p>
      <div className="flex gap-1">
        <div
          ref={scroller}
          className="max-h-[32rem] min-w-0 flex-1 overflow-auto rounded-md border border-border bg-background p-3"
        >
          <div ref={content} className="relative flex flex-col gap-3">
            {diff.units.map((unit, index) =>
              unit.status === 'removed' ? (
                <div key={index} data-unit={index}>
                  <RemovedRow unit={unit} />
                </div>
              ) : (
                <div
                  key={index}
                  data-unit={index}
                  data-change={unit.status === 'same' ? undefined : unit.status}
                  className={`pl-[calc(0.75rem+2px)] ${unit.status === 'same' || marksRows(unit) ? '' : BAR[unit.status]}`}
                >
                  {unit.status !== 'same' ? (
                    <span
                      className={`mb-1 inline-block rounded px-1.5 text-[11px] ${TEXT[unit.status]}`}
                    >
                      {LABEL[unit.status]}
                    </span>
                  ) : null}
                  <Markdown
                    lineClass={
                      marksRows(unit)
                        ? (line) => {
                            const kind = unit.rows.get(line)
                            return kind ? ROW_BAR[kind] : undefined
                          }
                        : undefined
                    }
                  >
                    {unit.text}
                  </Markdown>
                </div>
              ),
            )}
          </div>
        </div>
        {diff.changes.length ? (
          <div
            aria-label="Changes in this spec"
            role="group"
            className="relative w-3 shrink-0 self-stretch rounded bg-muted/50"
          >
            {diff.changes.map((change, i) => (
              <button
                key={i}
                type="button"
                title={`${LABEL[change.kind]}, change ${i + 1} of ${diff.changes.length}`}
                aria-label={`${LABEL[change.kind]}, change ${i + 1} of ${diff.changes.length}`}
                onClick={() => jump(change.from)}
                style={{
                  top: `${ticks[i]?.top * 100 || 0}%`,
                  height: `max(${(ticks[i]?.height ?? 0) * 100}%, 10px)`,
                }}
                className={`absolute inset-x-[2px] flex items-center justify-center rounded-sm text-[8px] leading-none font-bold text-background ${TICK[change.kind]}`}
              >
                {GLYPH[change.kind]}
              </button>
            ))}
          </div>
        ) : null}
      </div>
    </div>
  )
}
