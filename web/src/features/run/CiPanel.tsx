import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import type { CiCheck, StepRow } from '@/lib/types'

const STATE_COLOUR: Record<CiCheck['state'], string> = {
  passing: '--s-done',
  failing: '--s-fail',
  pending: '--s-retry',
}

const SUMMARY: Record<string, string> = {
  passing: 'Checks passing',
  failing: 'Checks failing',
  pending: 'Checks running',
  none: 'No CI on this merge request',
  timeout: 'CI did not finish in time',
}

/** What CI said the last time the watch step looked: the verdict, each check, the pipeline link and the fix attempts used. */
export function CiPanel({ steps }: { steps: StepRow[] }) {
  const watch = [...steps].reverse().find((row) => row.step === 'watch_ci' && row.detail?.ci)
  const detail = watch?.detail
  if (!detail?.ci) return null
  const checks = detail.checks ?? []
  const attempts = detail.fix_attempts ?? 0
  const url =
    detail.pipeline_url && /^https?:\/\//.test(detail.pipeline_url) ? detail.pipeline_url : null

  return (
    <Card aria-label="CI">
      <CardHeader>
        <CardTitle>CI</CardTitle>
        {url ? (
          <a href={url} target="_blank" rel="noreferrer" className="text-primary underline">
            Open the pipeline
          </a>
        ) : null}
      </CardHeader>
      <CardContent className="flex flex-col gap-2">
        <p>
          {SUMMARY[detail.ci] ?? `CI ${detail.ci}`}
          {attempts > 0 ? (
            <span className="text-muted-foreground">
              {' '}
              · {attempts} fix {attempts === 1 ? 'attempt' : 'attempts'} used
            </span>
          ) : null}
        </p>
        {checks.length > 0 ? (
          <ul aria-label="Checks" className="flex flex-col gap-1">
            {checks.map((check) => (
              <li key={check.name} className="flex items-baseline gap-3">
                <span className="label w-28 shrink-0 truncate" title={check.name}>
                  {check.name}
                </span>
                <span style={{ color: `var(${STATE_COLOUR[check.state]})` }}>{check.state}</span>
              </li>
            ))}
          </ul>
        ) : null}
      </CardContent>
    </Card>
  )
}
