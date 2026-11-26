import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { artifactUrl } from '@/lib/api'
import { useArtifacts } from '@/lib/queries'
import type { RunView } from '@/lib/types'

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
            <li key={item.name} className="flex flex-wrap items-baseline justify-between gap-2">
              <span className="break-all">{item.name}</span>
              <span className="flex flex-wrap gap-2">
                {item.versions.map((v) => (
                  <a
                    key={v.version}
                    href={artifactUrl(view.run_id, item.name, v.version)}
                    target="_blank"
                    rel="noreferrer"
                    className="text-primary underline"
                    title={`${v.writer} · ${v.step} · ${v.size} bytes`}
                  >
                    {`version ${v.version}`}
                  </a>
                ))}
              </span>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  )
}
