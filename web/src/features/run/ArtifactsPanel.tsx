import { useState } from 'react'
import { Markdown } from '@/components/Markdown'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { artifactUrl } from '@/lib/api'
import { splitFrontMatter } from '@/lib/frontMatter'
import { useArtifact, useArtifacts } from '@/lib/queries'
import type { ArtifactEntry, RunView } from '@/lib/types'

const FINISHED = ['COMPLETED', 'CANCELLED', 'UNKNOWN']

/** What the run's stages stored, with every version. A rerun adds a version and never replaces one. */
export function ArtifactsPanel({ view }: { view: RunView }) {
  const found = useArtifacts(view.run_id, !FINISHED.includes(view.state))
  const items = found.data?.artifacts ?? []
  if (items.length === 0) return null
  return (
    <Card>
      <CardHeader>
        <CardTitle>Artifacts</CardTitle>
      </CardHeader>
      <CardContent>
        <ul aria-label="Artifacts" className="flex flex-col gap-2">
          {items.map((item) => (
            <ArtifactRow key={item.name} runId={view.run_id} item={item} />
          ))}
        </ul>
      </CardContent>
    </Card>
  )
}

function ArtifactRow({ runId, item }: { runId: string; item: ArtifactEntry }) {
  const [open, setOpen] = useState(false)
  const latest = Math.max(...item.versions.map((v) => v.version))
  const previewable = item.name.endsWith('.md')
  return (
    <li className="flex flex-col gap-2">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <span className="break-all">{item.name}</span>
        <span className="flex flex-wrap items-center gap-2">
          {item.versions.map((v) => (
            <span key={v.version} className="flex items-center gap-2">
              <a
                href={artifactUrl(runId, item.name, v.version)}
                target="_blank"
                rel="noreferrer"
                className="text-primary underline"
                title={`${v.writer} · ${v.step} · ${v.size} bytes`}
              >
                {`version ${v.version}`}
              </a>
              {previewable && v.version === latest ? (
                <Button variant="outline" aria-expanded={open} onClick={() => setOpen(!open)}>
                  {open ? 'Hide preview' : 'Preview'}
                </Button>
              ) : null}
            </span>
          ))}
        </span>
      </div>
      {open ? <ArtifactPreview runId={runId} name={item.name} version={latest} /> : null}
    </li>
  )
}

function ArtifactPreview({
  runId,
  name,
  version,
}: {
  runId: string
  name: string
  version: number
}) {
  const found = useArtifact(runId, name, version)
  if (found.isError) {
    return (
      <p role="alert" className="text-s-fail">
        {`${name} could not be loaded. Close the preview and try again.`}
      </p>
    )
  }
  if (!found.data) return <p className="text-muted-foreground">Loading the preview...</p>
  return (
    <div
      aria-label={`Preview of ${name}`}
      className="max-h-[32rem] overflow-auto rounded-md border border-border bg-background p-3"
    >
      <Markdown>{splitFrontMatter(found.data.content).body}</Markdown>
    </div>
  )
}
