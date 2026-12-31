import { api } from '@/lib/api'
import { useArtifact, useFigure } from '@/lib/queries'
import type { ArtifactRef, SpecFigure } from '@/lib/types'
import { svgSource } from '@/lib/figures'
import { FigureViewer } from './FigureViewer'

function download(name: string, text: string, type: string) {
  const url = URL.createObjectURL(new Blob([text], { type }))
  const link = document.createElement('a')
  link.href = url
  link.download = name
  link.click()
  URL.revokeObjectURL(url)
}

function Figure({
  runId,
  figure,
  specVersion,
  note,
  onNote,
}: {
  runId: string
  figure: SpecFigure
  specVersion: number
  /** The person's words on this figure, or null when it is not selected. Absent for a read-only view. */
  note?: string | null
  onNote?: (note: string | null) => void
}) {
  const image = useFigure(runId, figure.image, specVersion)
  const selected = note !== null && note !== undefined
  return (
    <li
      aria-label={figure.title}
      className={`flex flex-col gap-2 rounded-md border p-3 ${selected ? 'border-primary' : 'border-border'}`}
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <span className="font-medium">{figure.title}</span>
        {figure.changed ? (
          <span className="rounded bg-s-wait/15 px-1.5 text-[11px] text-s-wait">Redrawn</span>
        ) : null}
      </div>
      {image.isError ? (
        <p role="alert" className="text-s-fail">
          The figure could not be loaded. Reload the page to try again.
        </p>
      ) : !image.data ? (
        <p className="text-muted-foreground">Loading the figure...</p>
      ) : (
        <FigureViewer svg={image.data.content} title={figure.title} />
      )}
      <div className="flex flex-wrap gap-3 text-[13px]">
        {onNote ? (
          <button
            type="button"
            aria-pressed={selected}
            onClick={() => onNote(selected ? null : '')}
            className="underline"
          >
            {selected ? 'Clear the note' : 'Write a note on this figure'}
          </button>
        ) : null}
        {image.data ? (
          <a
            href={svgSource(image.data.content)}
            download={`${figure.id}.drawio.svg`}
            className="underline"
          >
            Download {figure.id}.drawio.svg
          </a>
        ) : null}
        <button
          type="button"
          className="underline"
          onClick={async () => {
            const source = await api.artifact(runId, figure.source)
            download(`${figure.id}.drawio`, source.content, 'application/xml')
          }}
        >
          Download {figure.id}.drawio
        </button>
      </div>
      {selected ? (
        <label className="flex flex-col gap-1">
          <span className="text-[11px] text-muted-foreground">
            What should change in {figure.title}
          </span>
          <textarea
            value={note}
            onChange={(event) => onNote?.(event.target.value)}
            rows={2}
            className="rounded-md border border-border bg-background p-2"
          />
        </label>
      ) : null}
    </li>
  )
}

/**
 * The spec's figures, each opened fitted and switched to its actual size by a press. With `notes`, a person selects a
 * figure and writes what should change; the notes go with the round's answers and the shaper redraws the figure.
 */
export function SpecFigures({
  runId,
  specRef,
  notes,
  onNotes,
}: {
  runId: string
  specRef: ArtifactRef | undefined
  notes?: Record<string, string>
  onNotes?: (notes: Record<string, string>) => void
}) {
  const found = useArtifact(runId, 'spec.json', specRef?.version ?? 0, specRef !== undefined)
  let figures: SpecFigure[] = []
  try {
    figures = found.data ? ((JSON.parse(found.data.content).figures ?? []) as SpecFigure[]) : []
  } catch {
    figures = []
  }
  if (!specRef || figures.length === 0) return null
  return (
    <section aria-label="Figures" className="flex flex-col gap-2">
      <h3 className="font-medium">Figures ({figures.length})</h3>
      <ul className="flex flex-col gap-3">
        {figures.map((figure) => (
          <Figure
            key={figure.id}
            runId={runId}
            figure={figure}
            specVersion={specRef.version}
            note={onNotes ? (notes?.[figure.id] ?? null) : undefined}
            onNote={
              onNotes
                ? (text) => {
                    const next = { ...notes }
                    if (text === null) delete next[figure.id]
                    else next[figure.id] = text
                    onNotes(next)
                  }
                : undefined
            }
          />
        ))}
      </ul>
    </section>
  )
}
