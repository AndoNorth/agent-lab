import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { formatDuration } from '@/lib/format'
import { STEP_LABELS } from '@/lib/steps'
import type { RunView, StepRow } from '@/lib/types'

const COLUMNS = [
  'Step',
  'Model',
  'Turns',
  'Tools',
  'Input',
  'Output',
  'Cache read',
  'Cache write',
  'Cost',
  'Time',
]

const n = (value: number | undefined) => (value ?? 0).toLocaleString()
const usd = (value: number) => `$${value.toFixed(4)}`
const cell = 'px-2 py-1'
const num = `${cell} text-right`

/** A row is model-backed once it has recorded a model or any tokens. */
const modelBacked = (row: StepRow) => Boolean(row.detail?.model) || row.tokens > 0

/** What each model-backed step attempt used, a total for the run, and the mix of models. */
export function UsagePanel({ view }: { view: RunView }) {
  const rows = view.steps.filter(modelBacked)
  if (rows.length === 0) return null

  const sum = (pick: (row: StepRow) => number | undefined) =>
    rows.reduce((total, row) => total + (pick(row) ?? 0), 0)
  const byModel = new Map<string, { tokens: number; cost: number }>()
  for (const row of rows) {
    const key = row.detail?.model ?? 'unknown model'
    const entry = byModel.get(key) ?? { tokens: 0, cost: 0 }
    entry.tokens += row.tokens
    entry.cost += row.cost_usd
    byModel.set(key, entry)
  }
  const models = [...byModel].sort((a, b) => b[1].tokens - a[1].tokens)
  const { spent_tokens, total_tokens, cost_usd, cache_reads_per_token = 1 } = view.budget
  const cacheReads = sum((r) => r.detail?.cache_read_tokens)

  return (
    <Card>
      <CardHeader>
        <CardTitle>Usage</CardTitle>
        <span className="text-[11px] text-muted-foreground">
          {spent_tokens.toLocaleString()} of {total_tokens.toLocaleString()} tokens
        </span>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <div className="overflow-x-auto">
          <table aria-label="Usage by step" className="w-full min-w-max text-left tabular-nums">
            <thead className="text-[11px] text-muted-foreground">
              <tr>
                {COLUMNS.map((h, i) => (
                  <th key={h} scope="col" className={i > 1 ? num : cell}>
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => {
                const d = row.detail
                return (
                  <tr key={`${row.step}-${row.iteration}`} className="border-t border-border">
                    <td className={cell}>
                      {STEP_LABELS[row.step]}
                      {row.iteration > 1 ? ` #${row.iteration}` : ''}
                    </td>
                    <td className={cell}>{d?.model ?? ''}</td>
                    <td className={num}>{d?.turns ?? ''}</td>
                    <td className={num}>{d?.tool_calls ?? ''}</td>
                    <td className={num}>{n(d?.input_tokens)}</td>
                    <td className={num}>{n(d?.output_tokens)}</td>
                    <td className={num}>{n(d?.cache_read_tokens)}</td>
                    <td className={num}>{n(d?.cache_creation_tokens)}</td>
                    <td className={num}>{usd(row.cost_usd)}</td>
                    <td className={num}>{formatDuration(row.duration_ms)}</td>
                  </tr>
                )
              })}
            </tbody>
            <tfoot className="font-semibold">
              <tr className="border-t border-border">
                <td className={cell}>Total</td>
                <td className={cell} />
                <td className={num}>{sum((r) => r.detail?.turns)}</td>
                <td className={num}>{sum((r) => r.detail?.tool_calls)}</td>
                <td className={num}>{n(sum((r) => r.detail?.input_tokens))}</td>
                <td className={num}>{n(sum((r) => r.detail?.output_tokens))}</td>
                <td className={num}>{n(sum((r) => r.detail?.cache_read_tokens))}</td>
                <td className={num}>{n(sum((r) => r.detail?.cache_creation_tokens))}</td>
                <td className={num}>{usd(cost_usd)}</td>
                <td className={cell} />
              </tr>
            </tfoot>
          </table>
        </div>
        {cache_reads_per_token > 1 && cacheReads > 0 ? (
          <p className="text-[11px] text-muted-foreground">
            Cache reads count 1 token in {cache_reads_per_token} against the budget.
          </p>
        ) : null}
        <ul aria-label="Usage by model" className="flex flex-col gap-1">
          {models.map(([model, m]) => (
            <li key={model}>
              {model} - {m.tokens.toLocaleString()} tokens - {usd(m.cost)}
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  )
}
