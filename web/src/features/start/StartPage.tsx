import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { errorMessage } from '@/lib/api'
import { useStartRun, useTickets } from '@/lib/queries'
import { PRESETS, type Preset, type Ticket } from '@/lib/types'

function groupByProject(tickets: Ticket[]): [string, Ticket[]][] {
  const groups = new Map<string, Ticket[]>()
  for (const ticket of tickets) groups.set(ticket.project, [...(groups.get(ticket.project) ?? []), ticket])
  return [...groups.entries()]
}

export function StartPage() {
  const tickets = useTickets()
  const start = useStartRun()
  const navigate = useNavigate()
  const [ticketKey, setTicketKey] = useState<string | null>(null)
  const [preset, setPreset] = useState<Preset | null>(null)
  const groups = useMemo(() => groupByProject(tickets.data ?? []), [tickets.data])
  const canStart = ticketKey !== null && preset !== null && !start.isPending

  function onStart() {
    if (ticketKey === null || preset === null) return
    start.mutate({ ticketKey, preset }, { onSuccess: ({ run_id }) => navigate(`/runs/${run_id}`) })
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
          {tickets.isSuccess && groups.length === 0 ? <p className="text-muted-foreground">No tickets available.</p> : null}
          {groups.map(([project, items]) => (
            <fieldset key={project} aria-label={project} className="flex flex-col gap-1">
              <legend className="label mb-1">{project}</legend>
              {items.map((ticket) => (
                <label
                  key={ticket.key}
                  className="grid cursor-pointer grid-cols-[16px_minmax(0,1fr)_auto] items-center gap-x-2 gap-y-0.5 rounded-md border border-transparent px-2 py-1.5 hover:bg-muted has-[:checked]:border-primary has-[:checked]:bg-muted has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring md:grid-cols-[16px_88px_minmax(0,1fr)_auto]"
                >
                  <input
                    type="radio"
                    name="ticket"
                    value={ticket.key}
                    checked={ticketKey === ticket.key}
                    disabled={start.isPending}
                    onChange={() => {
                      setTicketKey(ticket.key)
                      start.reset()
                    }}
                    className="accent-primary"
                  />
                  <span className="font-semibold">{ticket.key}</span>
                  <span className="order-last col-span-3 pl-6 md:order-none md:col-span-1 md:truncate md:pl-0">{ticket.summary}</span>
                  <span className="text-[11px] text-muted-foreground">
                    {ticket.type} · {ticket.priority}
                  </span>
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
              <span className="whitespace-nowrap">Total {PRESETS[preset].total.toLocaleString('en-US')}</span> ·{' '}
              <span className="whitespace-nowrap">Plan {PRESETS[preset].plan.toLocaleString('en-US')}</span> ·{' '}
              <span className="whitespace-nowrap">Implement {PRESETS[preset].implement.toLocaleString('en-US')}</span>
            </p>
          ) : (
            <p className="text-[11px] text-muted-foreground">Choose a budget to enable Start.</p>
          )}
          {start.isError ? (
            <p role="alert" className="text-s-fail">
              Could not start the run: {errorMessage(start.error)}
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
