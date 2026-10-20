import { useMemo, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { StateBadge } from '@/components/StateBadge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { busyRunId, errorMessage, startRefusal } from '@/lib/api'
import { buildHomeRows, waitingOn, type HomeRow } from '@/lib/homeRows'
import { useRate, useRuns, useStartRun, useTickets } from '@/lib/queries'
import { STEP_LABELS, stepPosition } from '@/lib/steps'
import { PRESETS, type Preset, type RunSummary, type TicketSummary } from '@/lib/types'

// Tickets are grouped by team when the tracker has teams, else by project. A tracker with neither (a GitHub repo, a
// todo list) gets one unlabelled group.
function groupByProject(tickets: TicketSummary[]): [string | null, TicketSummary[]][] {
  const groups = new Map<string | null, TicketSummary[]>()
  for (const ticket of tickets) {
    const project = ticket.team ?? ticket.project ?? null
    groups.set(project, [...(groups.get(project) ?? []), ticket])
  }
  return [...groups.entries()]
}

// The tracker's own word when it has one (JIRA's To Do), so the page can be read against the board; else Ready.
function ReadyBadge({ label }: { label?: string }) {
  return (
    <span className="order-3 inline-flex h-[22px] items-center justify-self-end rounded-[3px] border border-primary/40 px-2 md:order-none text-[10.5px] font-bold uppercase tracking-[0.04em] text-primary">
      {label ?? 'Ready'}
    </span>
  )
}

function details(ticket: TicketSummary): string {
  return [ticket.type, ticket.priority].filter(Boolean).join(' · ')
}

// A marker (a radio for a ready ticket), the key and title, the state, and for an open run its step and Open run.
// On a narrow screen the first line is the ticket and its state, and an open run's second line is its step and link.
const ROW = 'grid items-center gap-x-2 rounded-md border border-transparent px-2 py-1.5'

function Ticket({ ticketKey, title }: { ticketKey: string; title: string | undefined }) {
  return (
    <span className="order-2 min-w-0 truncate md:order-none">
      <span className="mr-2 inline-block font-semibold md:mr-0 md:min-w-[88px]">{ticketKey}</span>
      {title}
    </span>
  )
}

function RunRow({ run, ticket }: { run: RunSummary; ticket: TicketSummary | null }) {
  const waiting = waitingOn(run.state)
  const where = run.state === 'RUNNING' && run.current_step ? stepPosition(run.current_step) : null
  const detail =
    waiting ?? where ?? (run.current_step ? `At ${STEP_LABELS[run.current_step]}` : null)
  return (
    <li
      className={`${ROW} grid-cols-[16px_minmax(0,1fr)_auto] md:grid-cols-[16px_minmax(0,1fr)_auto_auto_auto]`}
    >
      <span aria-hidden="true" className="order-1 md:order-none" />
      <Ticket ticketKey={run.ticket_key} title={run.title || ticket?.title} />
      <span className="order-4 col-start-2 truncate text-[11px] text-muted-foreground md:order-none md:col-start-auto">
        {detail}
      </span>
      <span className="order-3 justify-self-end md:order-none">
        <StateBadge state={run.state} label={waiting ? 'Waiting on you' : undefined} />
      </span>
      <Link
        to={`/runs/${run.run_id}`}
        className="order-5 justify-self-end whitespace-nowrap underline md:order-none"
      >
        Open run
      </Link>
    </li>
  )
}

export function StartPage() {
  const tickets = useTickets()
  const runs = useRuns()
  const start = useStartRun()
  const rate = useRate().data
  const navigate = useNavigate()
  const [ticketId, setTicketId] = useState<string | null>(null)
  const [preset, setPreset] = useState<Preset | null>(null)
  const rows = useMemo(
    () => buildHomeRows(tickets.data ?? [], runs.data ?? []),
    [tickets.data, runs.data],
  )
  const ready = useMemo(
    () => rows.filter((r): r is Extract<HomeRow, { kind: 'ready' }> => r.kind === 'ready'),
    [rows],
  )
  const open = rows.filter((r): r is Extract<HomeRow, { kind: 'run' }> => r.kind === 'run')
  const groups = useMemo(() => groupByProject(ready.map((r) => r.ticket)), [ready])
  // A ticket that got an open run since it was picked is no longer something to start.
  const selected = ready.some((r) => r.ticket.id === ticketId) ? ticketId : null
  const canStart = selected !== null && preset !== null && !start.isPending
  const busyRun = busyRunId(start.error)

  function onStart() {
    if (selected === null || preset === null) return
    start.mutate(
      { ticketId: selected, preset },
      { onSuccess: ({ run_id }) => navigate(`/runs/${run_id}`) },
    )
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
          {runs.isError ? (
            <p role="alert" className="text-s-fail">
              Could not load runs: {errorMessage(runs.error)}
            </p>
          ) : null}
          {open.length > 0 ? (
            <fieldset aria-label="Open runs" className="flex flex-col gap-1">
              <legend className="label mb-1">Open runs</legend>
              <ul className="flex flex-col gap-1">
                {open.map(({ run, ticket }) => (
                  <RunRow key={run.run_id} run={run} ticket={ticket} />
                ))}
              </ul>
            </fieldset>
          ) : null}
          {tickets.isSuccess && open.length === 0 && groups.length === 0 ? (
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
                  className={`${ROW} grid-cols-[16px_minmax(0,1fr)_auto] md:grid-cols-[16px_minmax(0,1fr)_auto_auto] cursor-pointer hover:bg-muted has-[:checked]:border-primary has-[:checked]:bg-muted has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring`}
                >
                  <input
                    type="radio"
                    name="ticket"
                    value={ticket.id}
                    checked={selected === ticket.id}
                    disabled={start.isPending}
                    onChange={() => {
                      setTicketId(ticket.id)
                      start.reset()
                    }}
                    className="accent-primary"
                  />
                  <Ticket ticketKey={ticket.key} title={ticket.title} />
                  <span className="hidden text-[11px] text-muted-foreground md:block">
                    {details(ticket)}
                  </span>
                  <ReadyBadge label={ticket.tracker_status} />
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
