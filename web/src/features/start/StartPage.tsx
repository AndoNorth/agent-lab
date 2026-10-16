import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Link } from 'react-router-dom'
import { busyRunId, errorMessage, startRefusal } from '@/lib/api'
import { useRate, useStartRun, useTickets } from '@/lib/queries'
import { PRESETS, type Preset, type TicketSummary } from '@/lib/types'

// A tracker with no projects (a GitHub repo, a todo list) gets one unlabelled group.
function groupByProject(tickets: TicketSummary[]): [string | null, TicketSummary[]][] {
  const groups = new Map<string | null, TicketSummary[]>()
  for (const ticket of tickets) {
    const project = ticket.project ?? null
    groups.set(project, [...(groups.get(project) ?? []), ticket])
  }
  return [...groups.entries()]
}

function details(ticket: TicketSummary): string {
  return [ticket.type, ticket.priority].filter(Boolean).join(' · ')
}

export function StartPage() {
  const tickets = useTickets()
  const start = useStartRun()
  const rate = useRate().data
  const navigate = useNavigate()
  const [ticketId, setTicketId] = useState<string | null>(null)
  const [preset, setPreset] = useState<Preset | null>(null)
  const groups = useMemo(() => groupByProject(tickets.data ?? []), [tickets.data])
  const canStart = ticketId !== null && preset !== null && !start.isPending
  const busyRun = busyRunId(start.error)

  function onStart() {
    if (ticketId === null || preset === null) return
    start.mutate({ ticketId, preset }, { onSuccess: ({ run_id }) => navigate(`/runs/${run_id}`) })
  }

  return (
    <div className="grid gap-6 md:grid-cols-[minmax(0,1fr)_320px]">
      <Card>
        <CardHeader>
          <CardTitle>Pick a ticket</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          {tickets.isPending ? <p className="text-muted-foreground">Loading tickets...</p> : null}
          {tickets.isError ? (
            <p role="alert" className="text-s-fail">
              Could not load tickets: {errorMessage(tickets.error)}
            </p>
          ) : null}
          {tickets.isSuccess && groups.length === 0 ? (
            <p className="text-muted-foreground">No tickets available.</p>
          ) : null}
          {groups.map(([project, items]) => (
            <fieldset
              key={project ?? ''}
              aria-label={project ?? 'Tickets'}
              className="flex flex-col gap-1"
            >
              {project ? <legend className="label mb-1">{project}</legend> : null}
              {items.map((ticket) => (
                <label
                  key={ticket.id}
                  className="grid cursor-pointer grid-cols-[16px_minmax(0,1fr)_auto] items-center gap-x-2 gap-y-0.5 rounded-md border border-transparent px-2 py-1.5 hover:bg-muted has-[:checked]:border-primary has-[:checked]:bg-muted has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring md:grid-cols-[16px_88px_minmax(0,1fr)_auto]"
                >
                  <input
                    type="radio"
                    name="ticket"
                    value={ticket.id}
                    checked={ticketId === ticket.id}
                    disabled={start.isPending}
                    onChange={() => {
                      setTicketId(ticket.id)
                      start.reset()
                    }}
                    className="accent-primary"
                  />
                  <span className="font-semibold">{ticket.key}</span>
                  <span className="order-last col-span-3 pl-6 md:order-none md:col-span-1 md:truncate md:pl-0">
                    {ticket.title}
                  </span>
                  <span className="text-[11px] text-muted-foreground">{details(ticket)}</span>
                </label>
              ))}
            </fieldset>
          ))}
        </CardContent>
      </Card>

      <Card className="h-fit md:sticky md:top-6">
        <CardHeader>
          <CardTitle>Budget</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          <fieldset aria-label="Budget preset" className="flex flex-col gap-1.5">
            {(Object.keys(PRESETS) as Preset[]).map((key) => (
              <label
                key={key}
                className="flex cursor-pointer items-center justify-between gap-2 rounded-md border border-border px-3 py-2 hover:bg-muted has-[:checked]:border-primary has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring"
              >
                <span className="flex items-center gap-2">
                  <input
                    type="radio"
                    name="preset"
                    value={key}
                    checked={preset === key}
                    disabled={start.isPending}
                    onChange={() => {
                      setPreset(key)
                      start.reset()
                    }}
                    className="accent-primary"
                  />
                  {key} tokens
                </span>
              </label>
            ))}
          </fieldset>
          {preset ? (
            <p className="text-[11px] text-muted-foreground">
              <span className="whitespace-nowrap">
                Total {PRESETS[preset].total.toLocaleString('en-US')}
              </span>{' '}
              ·{' '}
              <span className="whitespace-nowrap">
                Plan {PRESETS[preset].plan.toLocaleString('en-US')}
              </span>{' '}
              ·{' '}
              <span className="whitespace-nowrap">
                Implement {PRESETS[preset].implement.toLocaleString('en-US')}
              </span>
            </p>
          ) : (
            <p className="text-[11px] text-muted-foreground">Choose a budget to enable Start.</p>
          )}
          {busyRun ? (
            <p role="alert" className="text-s-fail">
              This ticket already has a run in progress.{' '}
              <Link to={`/runs/${busyRun}`} className="underline">
                Open it
              </Link>
            </p>
          ) : start.isError ? (
            <p role="alert" className="text-s-fail">
              {startRefusal(start.error) ?? `Could not start the run: ${errorMessage(start.error)}`}
            </p>
          ) : null}
          {rate && !rate.degraded ? (
            <p className="text-[11px] text-muted-foreground">
              Runs this hour: {rate.used} of {rate.cap}
            </p>
          ) : null}
          <Button onClick={onStart} disabled={!canStart}>
            {start.isPending ? 'Starting...' : 'Start run'}
          </Button>
        </CardContent>
      </Card>
    </div>
  )
}
