import { RefreshCw } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { errorMessage } from '@/lib/api'
import { formatClock } from '@/lib/format'
import { useReapplyStatus, useRunSync } from '@/lib/queries'
import type { RunView } from '@/lib/types'

function link(url: string | null, label: string) {
  return url && /^https?:\/\//.test(url) ? (
    <a href={url} target="_blank" rel="noreferrer" className="text-primary underline">
      {label}
    </a>
  ) : (
    <span>{label}</span>
  )
}

function Row({
  name,
  children,
  ok,
  readOnly = false,
}: {
  name: string
  children: React.ReactNode
  ok: boolean
  /** A read-only tracker holds no state of the agent, so there is nothing to be in or out of sync with. */
  readOnly?: boolean
}) {
  const fine = ok || readOnly
  return (
    <div className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5">
      <span className="label w-28 shrink-0">{name}</span>
      <span className={fine ? '' : 'text-s-retry'}>{children}</span>
      {readOnly ? (
        <span className="text-[11px] text-muted-foreground">read-only</span>
      ) : (
        <span className="text-[11px]" style={{ color: `var(${ok ? '--s-done' : '--s-retry'})` }}>
          {ok ? 'in sync' : 'out of sync'}
        </span>
      )}
    </div>
  )
}

/**
 * What the tracker and the code host show against what the run implies. Temporal is the source of truth,
 * so a mismatch is shown and never corrected unless the person asks with Reapply status.
 */
export function TrackerStrip({ view }: { view: RunView }) {
  const sync = useRunSync(view.run_id, view.state, view.mr?.id ?? null)
  const reapply = useReapplyStatus(view.run_id)
  const data = sync.data
  const busy = sync.isFetching || reapply.isPending
  const readOnly = view.ticket?.read_only === true || data?.tracker.read_only === true
  // The last status the agent would have set is where a person should leave the ticket.
  const nextForPerson = [...view.skipped].reverse().find((skip) => skip.wanted)?.wanted ?? null

  return (
    <Card>
      <CardHeader className="flex-wrap">
        <CardTitle>Tracker and MR</CardTitle>
        <div className="flex gap-2 [&>button]:whitespace-nowrap">
          {data && !data.tracker.in_sync && data.tracker.expected !== null ? (
            <Button variant="outline" onClick={() => reapply.mutate()} disabled={busy}>
              Reapply status
            </Button>
          ) : null}
          <Button variant="outline" onClick={() => sync.refetch()} disabled={busy}>
            <RefreshCw size={12} aria-hidden="true" />
            Check now
          </Button>
        </div>
      </CardHeader>
      <CardContent className="flex flex-col gap-2">
        {view.warnings.length > 0 ? (
          <ul aria-label="Warnings" className="flex flex-col gap-1 text-s-retry">
            {view.warnings.map((warning, index) => (
              <li key={index}>{warning.message}</li>
            ))}
          </ul>
        ) : null}
        {readOnly ? (
          <p className="text-muted-foreground">
            The tracker is read-only: the agent does not write to the ticket, and a person moves it.
            The merge request link reaches people through the merge request and this page.
          </p>
        ) : null}
        {readOnly && nextForPerson ? (
          <p aria-label="Next in the tracker">
            Next in the tracker: move{' '}
            {link(data?.tracker.url ?? null, view.ticket?.key ?? 'the ticket')} to{' '}
            <strong>{nextForPerson}</strong>.
          </p>
        ) : null}
        {view.skipped.length > 0 ? (
          <ul
            aria-label="Skipped tracker writes"
            className="flex flex-col gap-1 text-[11px] text-muted-foreground"
          >
            {view.skipped.map((skip, index) => (
              <li key={index}>{skip.message}</li>
            ))}
          </ul>
        ) : null}
        {sync.isPending ? <p className="text-muted-foreground">Checking the tracker...</p> : null}
        {sync.isError && !data ? (
          <p role="status" className="text-s-retry">
            Could not check the tracker: {errorMessage(sync.error)}
          </p>
        ) : null}
        {reapply.isError ? (
          <p role="alert" className="text-s-fail">
            Could not reapply the status: {errorMessage(reapply.error)}
          </p>
        ) : null}
        {data ? (
          <>
            <Row name="Ticket" ok={data.tracker.in_sync} readOnly={readOnly}>
              {link(
                data.tracker.url,
                data.tracker.status ?? (readOnly ? (view.ticket?.key ?? 'ticket') : 'no status'),
              )}
              {!readOnly && data.tracker.expected !== null && !data.tracker.in_sync
                ? ` (expected ${data.tracker.expected})`
                : null}
            </Row>
            {data.mr ? (
              <Row name="Merge request" ok={data.mr.in_sync}>
                {link(data.mr.url, data.mr.state)}
                {data.mr.ci ? ` · checks ${data.mr.ci}` : null}
              </Row>
            ) : (
              <p className="text-[11px] text-muted-foreground">No merge request yet.</p>
            )}
            {data.reason ? <p className="text-s-retry">{data.reason}</p> : null}
            <p className="text-[11px] text-muted-foreground">
              Checked {formatClock(data.checked_at)}
            </p>
          </>
        ) : null}
      </CardContent>
    </Card>
  )
}
