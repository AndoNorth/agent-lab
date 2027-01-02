import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { breakdown, largestSentence, type Bar, type Segment } from '@/lib/breakdown'
import { formatBytes, formatDuration } from '@/lib/format'
import type { ResourcePeak, RunMetrics, RunView } from '@/lib/types'

// Segments of one bar differ by step, drawn as shades of one hue; a step that waits on a person is hatched
// instead, so it reads apart from worked steps without relying on colour.
const SHADES = ['bg-primary', 'bg-primary/70', 'bg-primary/50', 'bg-primary/35']
const WAIT_STYLE = {
  backgroundImage:
    'repeating-linear-gradient(45deg, transparent 0 4px, rgba(128,128,128,0.55) 4px 6px)',
}

function format(kind: 'time' | 'tokens' | 'cost', value: number): string {
  if (kind === 'time') return formatDuration(Math.round(value))
  if (kind === 'cost') return `$${value.toFixed(4)}`
  return value.toLocaleString()
}

function Row({
  kind,
  title,
  noun,
  bar,
  missing,
}: {
  kind: 'time' | 'tokens' | 'cost'
  title: string
  noun: string
  bar: Bar | null
  missing: string
}) {
  // A run whose steps recorded nothing (the mock stack prices no model) has no split to draw.
  if (bar?.total === 0) bar = null
  const sentence = largestSentence(bar, noun)
  const worked = bar?.segments.filter((s) => !s.waiting) ?? []
  const waited = bar?.segments.filter((s) => s.waiting) ?? []
  const waitedTotal = waited.reduce((t, s) => t + s.value, 0)
  const draw = (s: Segment, i: number) => (
    <div
      key={s.step}
      title={`${s.label}: ${format(kind, s.value)} (${s.share.toFixed(0)}%)`}
      className={
        s.waiting
          ? 'border-r border-background/60'
          : `${SHADES[i % SHADES.length]} border-r border-background/60`
      }
      style={{ width: `${s.share}%`, ...(s.waiting ? WAIT_STYLE : {}) }}
    />
  )
  return (
    <div className="flex flex-col gap-1">
      <div className="flex flex-wrap items-baseline justify-between gap-x-3">
        <span className="font-semibold">{title}</span>
        {bar ? (
          <span
            data-testid={`breakdown-${kind}-total`}
            className="text-[11px] text-muted-foreground"
          >
            {format(kind, bar.total)}
          </span>
        ) : null}
      </div>
      {bar ? (
        <>
          <div
            role="img"
            aria-label={`${title} by step`}
            data-testid={`breakdown-${kind}-bar`}
            className="flex h-3 w-full overflow-hidden rounded bg-muted"
          >
            {worked.map(draw)}
            {waited.map(draw)}
          </div>
          <p className="text-[11px]" data-testid={`breakdown-${kind}-largest`}>
            {sentence}
          </p>
          {kind === 'time' && waited.length > 0 ? (
            <p className="text-[11px] text-muted-foreground" data-testid="breakdown-time-waiting">
              Hatched: waited on a person {formatDuration(waitedTotal)}
            </p>
          ) : null}
          <ul
            aria-label={`${title} by step`}
            className="flex flex-wrap gap-x-3 text-[11px] text-muted-foreground tabular-nums"
          >
            {bar.segments.map((s) => (
              <li key={s.step}>
                {s.label} {format(kind, s.value)} ({s.share.toFixed(0)}%)
              </li>
            ))}
          </ul>
        </>
      ) : (
        <p className="text-[11px] text-muted-foreground" data-testid={`breakdown-${kind}-missing`}>
          {missing}
        </p>
      )}
    </div>
  )
}

function Peak({ peak }: { peak: ResourcePeak | null | undefined }) {
  // A gap is shown as no line: a partial or missing peak is never drawn as zero.
  if (!peak || peak.cpu_pct.partial || peak.mem_bytes.partial) return null
  if (peak.cpu_pct.value === null || peak.mem_bytes.value === null) return null
  return (
    <div className="flex flex-col gap-1" data-testid="breakdown-peak">
      <div className="flex flex-wrap items-baseline justify-between gap-x-3">
        <span className="font-semibold">Peak CPU and memory</span>
        <span className="text-[11px] text-muted-foreground tabular-nums">
          {peak.cpu_pct.value.toFixed(1)}% CPU, {formatBytes(peak.mem_bytes.value)}
        </span>
      </div>
      <p className="text-[11px] text-muted-foreground">Sampled by {peak.methods.join(', ')}</p>
    </div>
  )
}

/**
 * Where a run's time, tokens and cost went, by step, from the run view's step rows or from a metrics answer, and the
 * run's sampled CPU and memory peak. A metrics answer carries its own peak; a run view takes `peak` from the caller.
 */
export function BreakdownPanel({
  source,
  peak,
}: {
  source: RunView | RunMetrics
  peak?: ResourcePeak | null
}) {
  const metrics = 'outcome' in source
  const data = breakdown(
    source.steps,
    metrics ? { tokens: source.tokens.partial, cost: source.cost_usd.partial } : {},
  )
  if (data === null) return null
  return (
    <Card>
      <CardHeader>
        <CardTitle>Where the time and tokens went</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <Row kind="time" title="Time" noun="time" bar={data.time} missing="" />
        <Row
          kind="tokens"
          title="Tokens"
          noun="tokens"
          bar={data.tokens}
          missing="No tokens are recorded for this run."
        />
        <Row
          kind="cost"
          title="Cost"
          noun="cost"
          bar={data.cost}
          missing="No cost is recorded for this run."
        />
        <Peak peak={metrics ? source.resource_peak : peak} />
      </CardContent>
    </Card>
  )
}
