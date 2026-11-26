import { Markdown } from '@/components/Markdown'
import { splitFrontMatter } from '@/lib/frontMatter'
import { useArtifact } from '@/lib/queries'
import { changedHeadings, splitSections } from '@/lib/specSections'

/** The draft spec as markdown. Sections that differ from the version before it carry a "Changed" mark. */
export function SpecPreview({ runId, version }: { runId: string; version: number }) {
  const current = useArtifact(runId, 'spec.md', version)
  const earlier = useArtifact(runId, 'spec.md', version - 1, version > 1)
  if (current.isError) {
    return (
      <p role="alert" className="text-s-fail">
        The draft spec could not be loaded. Reload the page to try again.
      </p>
    )
  }
  if (!current.data) return <p className="text-muted-foreground">Loading the draft spec...</p>
  const body = splitFrontMatter(current.data.content).body
  const before = version > 1 && earlier.data ? splitFrontMatter(earlier.data.content).body : null
  const changed = changedHeadings(before, body)
  return (
    <div
      aria-label="Draft spec"
      className="flex max-h-[32rem] flex-col gap-3 overflow-auto rounded-md border border-border bg-background p-3"
    >
      <p className="text-[11px] text-muted-foreground">Draft spec, version {version}</p>
      {splitSections(body).map((section, index) => (
        <section
          key={`${section.heading}-${index}`}
          className={
            changed.has(section.heading)
              ? 'border-l-2 border-primary pl-3'
              : 'pl-[calc(0.75rem+2px)]'
          }
        >
          {changed.has(section.heading) ? (
            <span className="mb-1 inline-block rounded bg-primary/15 px-1.5 text-[11px] text-primary">
              Changed
            </span>
          ) : null}
          <Markdown>{section.text}</Markdown>
        </section>
      ))}
    </div>
  )
}
