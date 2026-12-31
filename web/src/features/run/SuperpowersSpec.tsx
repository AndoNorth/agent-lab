import { Markdown } from '@/components/Markdown'
import { splitFrontMatter } from '@/lib/frontMatter'
import { useArtifact } from '@/lib/queries'
import { specSections } from '@/lib/specSections'
import type { ArtifactRef, SpecDecision, SpecFile } from '@/lib/types'

function parse(content: string | undefined): SpecFile | null {
  if (!content) return null
  try {
    return JSON.parse(content) as SpecFile
  } catch {
    return null
  }
}

function answerOf(d: SpecDecision): string {
  if (d.status !== 'closed')
    return d.status === 'held' ? 'Waiting for a later round' : 'Waiting for your answer'
  const label = d.options?.find((o) => o.id === d.answer)?.label ?? d.answer ?? 'No answer'
  return d.answered_by === 'agent' ? `${label} (the agent)` : label
}

/** The asked decisions, the approaches first: the calls the person makes in this spec. */
function callsOf(spec: SpecFile | null): SpecDecision[] {
  const asked = (spec?.decisions ?? []).filter((d) => d.tier === 'ask')
  return [...asked.filter((d) => d.approaches), ...asked.filter((d) => !d.approaches)]
}

/**
 * The superpowers spec as a document: its sections in order (intent, goals, approaches, design), then the calls
 * the person made. It holds no plan, because `implement` plans from the approved spec.
 */
export function SuperpowersSpec({
  runId,
  specMd,
  specJson,
}: {
  runId: string
  specMd: ArtifactRef
  specJson: ArtifactRef | undefined
}) {
  const md = useArtifact(runId, 'spec.md', specMd.version)
  const json = useArtifact(runId, 'spec.json', specJson?.version ?? 0, specJson !== undefined)
  if (md.isError) {
    return (
      <p role="alert" className="text-s-fail">
        The draft spec could not be loaded. Reload the page to try again.
      </p>
    )
  }
  if (!md.data) return <p className="text-muted-foreground">Loading the draft spec...</p>
  const sections = specSections(splitFrontMatter(md.data.content).body)
  const calls = callsOf(parse(json.data?.content))
  return (
    <article aria-label="Superpowers spec" className="flex flex-col gap-3">
      <p className="text-[11px] text-muted-foreground">
        Superpowers spec, version {specMd.version}
      </p>
      {sections.map((section, index) => (
        <section
          key={index}
          aria-label={section.title || 'Summary'}
          className="rounded-md border border-border bg-background p-3"
        >
          {section.title ? <h3 className="mb-1 font-medium">{section.title}</h3> : null}
          <Markdown>{section.text}</Markdown>
        </section>
      ))}
      {calls.length > 0 ? (
        <section
          aria-label="Your calls"
          className="rounded-md border border-border bg-background p-3"
        >
          <h3 className="mb-1 font-medium">Your calls</h3>
          <ul className="flex flex-col gap-1">
            {calls.map((d) => (
              <li key={d.id} className="flex flex-col">
                <span>
                  {d.title}
                  {d.approaches ? (
                    <span className="ml-2 rounded bg-primary/15 px-1.5 text-[11px] text-primary">
                      Approaches
                    </span>
                  ) : null}
                </span>
                <span className="text-muted-foreground">{answerOf(d)}</span>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </article>
  )
}
