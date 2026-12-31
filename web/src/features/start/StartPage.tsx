import { useMemo, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { StateBadge } from '@/components/StateBadge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { api, ApiError, busyRunId, errorMessage, startRefusal } from '@/lib/api'
import { buildHomeRows, waitingOn, type HomeRow } from '@/lib/homeRows'
import {
  useEvictTickets,
  useRate,
  useRefreshTickets,
  useRuns,
  useStartRun,
  useTargets,
  useTickets,
  useTrackerViews,
} from '@/lib/queries'
import { STEP_LABELS, stepPosition } from '@/lib/steps'
import {
  CLAUDE_EFFORTS,
  CLAUDE_MODELS,
  PRESETS,
  type ClaudeEffort,
  type ClaudeModel,
  type Preset,
  type RunSummary,
  type TicketSummary,
  type TicketView,
} from '@/lib/types'

const TOKEN_PREFIX = 'sk-ant-oat'
const FIELD = 'h-7 w-full min-w-0 max-w-full rounded-md border border-border bg-background px-2'
// Keeps the front of the page short: more than this many tickets is a cue to pick a narrower view.
const LIST_CAP = 40
const VIEW_KEY = 'sfct.ticketView'

// The choice lasts for the browser session. Storage can be blocked, so a failure just means no memory.
function loadView(): TicketView {
  try {
    const raw = JSON.parse(sessionStorage.getItem(VIEW_KEY) ?? '{}')
    return {
      ...(typeof raw.group === 'string' ? { group: raw.group } : {}),
      ...(typeof raw.sprint === 'string' ? { sprint: raw.sprint } : {}),
    }
  } catch {
    return {}
  }
}

function saveView(view: TicketView) {
  try {
    sessionStorage.setItem(VIEW_KEY, JSON.stringify(view))
  } catch {
    // Not remembered, and nothing else depends on it.
  }
}

function age(readAt: string | undefined, now = Date.now()): string | null {
  const then = readAt ? Date.parse(readAt) : NaN
  if (Number.isNaN(then)) return null
  const s = Math.max(0, Math.round((now - then) / 1000))
  if (s < 60) return 'just now'
  if (s < 3600) return `${Math.floor(s / 60)} min ago`
  return `${Math.floor(s / 3600)} h ago`
}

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

function Mark({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <span
      title={title}
      className="whitespace-nowrap rounded-[3px] border border-s-retry/50 px-1 text-[10px] font-bold uppercase tracking-[0.04em] text-s-retry"
    >
      {children}
    </span>
  )
}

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
  const [view, setView] = useState<TicketView>(loadView)
  const tickets = useTickets(view)
  const trackerViews = useTrackerViews().data
  const refresh = useRefreshTickets(view)
  const evict = useEvictTickets(view)
  const [confirmingClean, setConfirmingClean] = useState(false)
  const runs = useRuns()
  const start = useStartRun()
  const rate = useRate().data
  const targets = useTargets().data
  const navigate = useNavigate()
  const [ticketId, setTicketId] = useState<string | null>(null)
  const [preset, setPreset] = useState<Preset | null>(null)
  // The token lives only in this field's state until it is handed to /secrets, then it is dropped.
  const [token, setToken] = useState('')
  const [model, setModel] = useState<ClaudeModel>('haiku')
  const [effort, setEffort] = useState<ClaudeEffort | ''>('')
  const [owner, setOwner] = useState('')
  const [targetId, setTargetId] = useState<string | null>(null)
  const [workdir, setWorkdir] = useState('.')
  const [pipelineId, setPipelineId] = useState<string | null>(null)
  const [specTemplateId, setSpecTemplateId] = useState<string | null>(null)
  const [autoSpec, setAutoSpec] = useState(false)
  const [tokenError, setTokenError] = useState<string | null>(null)
  // The handle of a token that was stored for a start the server then refused, kept so a retry reuses it and never stores a second.
  const [held, setHeld] = useState<{ handle: string; ticketId: string } | null>(null)
  const [storing, setStoring] = useState(false)
  const rows = useMemo(
    () => buildHomeRows(tickets.data ?? [], runs.data ?? []),
    [tickets.data, runs.data],
  )
  const ready = useMemo(
    () => rows.filter((r): r is Extract<HomeRow, { kind: 'ready' }> => r.kind === 'ready'),
    [rows],
  )
  // Runs that ended for a ticket still offered for a new one, newest first: the page warns before a second start.
  const earlier = useMemo(() => {
    const byTicket = new Map<string, RunSummary[]>()
    for (const run of runs.data ?? [])
      byTicket.set(run.ticket_id, [...(byTicket.get(run.ticket_id) ?? []), run])
    for (const list of byTicket.values())
      list.sort((a, b) => (b.updated_at ?? '').localeCompare(a.updated_at ?? ''))
    return byTicket
  }, [runs.data])
  const open = rows.filter((r): r is Extract<HomeRow, { kind: 'run' }> => r.kind === 'run')
  const groups = useMemo(
    () => groupByProject(ready.slice(0, LIST_CAP).map((r) => r.ticket)),
    [ready],
  )
  // A ticket that got an open run since it was picked is no longer something to start.
  const selected = ready.some((r) => r.ticket.id === ticketId) ? ticketId : null
  // The page only offers a choice when there is one. A lone sandbox target keeps the plain start request.
  const targetList = targets && targets.targets.length > 1 ? targets.targets : null
  const target = targetList?.find((t) => t.id === (targetId ?? targets?.default)) ?? null
  // Like the repo select, a pipeline choice shows only when there is one to make. An untouched select sends no pipeline.
  // The repo's own default pipeline wins over the global one, the same order the wrapper applies when none is sent.
  const targetPipeline = targets?.targets.find(
    (t) => t.id === (targetId ?? targets.default),
  )?.pipeline
  const pipelineList = targets?.pipelines && targets.pipelines.length > 1 ? targets.pipelines : null
  const pipeline =
    pipelineList?.find(
      (p) => p.id === (pipelineId ?? targetPipeline ?? targets?.default_pipeline),
    ) ?? null
  // A speccing session's choices show for the pipeline the run will use, even when it is the only one: a lone shaping
  // pipeline still has a template and an auto mode to choose.
  const effective =
    targets?.pipelines?.find(
      (p) => p.id === (pipelineId ?? targetPipeline ?? targets?.default_pipeline),
    ) ?? null
  const templateList = effective?.shapes ? (targets?.spec_templates ?? null) : null
  const specTemplate =
    templateList?.find((t) => t.id === (specTemplateId ?? effective?.spec_template)) ?? null
  const where = {
    ...(target ? { target: target.id, workdir } : {}),
    ...(pipelineId !== null && pipeline ? { pipeline: pipeline.id } : {}),
    // An untouched template select sends none, so the pipeline's own default applies.
    ...(specTemplateId !== null && specTemplate ? { specTemplate: specTemplate.id } : {}),
    ...(effective?.shapes && autoSpec ? { autoSpec: true } : {}),
  }
  const pickedTicket = ready.find((r) => r.ticket.id === selected)?.ticket
  const pickedWarning =
    pickedTicket && (pickedTicket.stale || earlier.has(pickedTicket.id))
      ? { cacheOnly: pickedTicket.stale === true, runs: earlier.get(pickedTicket.id) ?? [] }
      : null
  const canStart =
    selected !== null &&
    preset !== null &&
    !start.isPending &&
    !storing &&
    (target === null || target.write)
  const busyRun = busyRunId(start.error)
  const choose = (next: TicketView) => {
    setView(next)
    saveView(next)
    setTicketId(null)
  }
  const stamp = tickets.data?.[0]
  const listAge = age(stamp?.read_at)
  const hidden = Math.max(0, ready.length - LIST_CAP)

  async function onStart() {
    if (selected === null || preset === null) return
    const label = owner.trim() ? { owner: owner.trim() } : {}
    const begin = (handle: string) =>
      start.mutate(
        {
          ticketId: selected,
          preset,
          secretHandle: handle,
          claudeModel: model,
          ...(effort ? { claudeEffort: effort } : {}),
          ...where,
          ...label,
        },
        {
          onSuccess: ({ run_id }) => {
            setHeld(null)
            void navigate(`/runs/${run_id}`)
          },
          // A handle the server no longer knows (spent or past its lifetime) cannot be retried, so it is dropped.
          onError: (error) =>
            setHeld(
              error instanceof ApiError && JSON.stringify(error.body).includes('secret_handle')
                ? null
                : { handle, ticketId: selected },
            ),
        },
      )
    const options = {
      onSuccess: ({ run_id }: { run_id: string }) => navigate(`/runs/${run_id}`),
    }
    const value = token.trim()
    if (!token && held?.ticketId === selected) return begin(held.handle)
    if (!token) return start.mutate({ ticketId: selected, preset, ...where, ...label }, options)
    if (!value.startsWith(TOKEN_PREFIX)) {
      setTokenError(`A Claude token starts with ${TOKEN_PREFIX}.`)
      return
    }
    setTokenError(null)
    setStoring(true)
    let handle: string
    try {
      handle = (await api.postSecret(value)).handle
    } catch {
      // The error is not shown as it came, so nothing the server echoed back can reach the page.
      setTokenError('Could not store the Claude token, so nothing was started.')
      return
    } finally {
      setToken('')
      setStoring(false)
    }
    begin(handle)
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
          {trackerViews && (trackerViews.groups.length > 0 || trackerViews.sprints.length > 0) ? (
            <div className="flex flex-wrap items-end gap-3" role="group" aria-label="Ticket view">
              {trackerViews.groups.length > 0 ? (
                <div className="flex flex-col gap-1">
                  <label className="label" htmlFor="view-group">
                    Group
                  </label>
                  <select
                    id="view-group"
                    value={view.group ?? ''}
                    onChange={(e) => choose({ ...view, group: e.target.value || undefined })}
                    className={FIELD}
                  >
                    <option value="">All groups</option>
                    {trackerViews.groups.map((g) => (
                      <option key={g} value={g}>
                        {g}
                      </option>
                    ))}
                  </select>
                </div>
              ) : null}
              {trackerViews.sprints.length > 0 ? (
                <div className="flex flex-col gap-1">
                  <div className="flex items-baseline gap-1.5">
                    <label className="label" htmlFor="view-sprint">
                      Sprint
                    </label>
                    <span className="text-[11px] text-muted-foreground">(optional)</span>
                  </div>
                  <select
                    id="view-sprint"
                    value={view.sprint ?? trackerViews.default_sprint ?? ''}
                    onChange={(e) => choose({ ...view, sprint: e.target.value || undefined })}
                    className={FIELD}
                  >
                    {trackerViews.sprints.map((sp) => (
                      <option key={sp} value={sp}>
                        {sp}
                      </option>
                    ))}
                  </select>
                </div>
              ) : null}
            </div>
          ) : null}
          {tickets.isSuccess ? (
            <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
              <span>
                {ready.length} {ready.length === 1 ? 'ticket' : 'tickets'}
                {listAge ? ` · read ${listAge}${stamp?.cached ? ' (cached)' : ''}` : ''}
              </span>
              <Button
                type="button"
                variant="outline"
                disabled={refresh.isPending}
                onClick={() => refresh.mutate()}
              >
                {refresh.isPending ? 'Refreshing...' : 'Refresh'}
              </Button>
              {confirmingClean ? (
                <span
                  className="flex flex-wrap items-center gap-2"
                  role="group"
                  aria-label="Confirm clean all"
                >
                  <span className="w-full">
                    Forget every cached read? Nothing changes in the tracker.
                  </span>
                  <Button
                    type="button"
                    variant="outline"
                    disabled={evict.isPending}
                    className="whitespace-nowrap"
                    onClick={() =>
                      evict.mutate(undefined, {
                        onSettled: () => setConfirmingClean(false),
                      })
                    }
                  >
                    Yes, clean all
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    className="whitespace-nowrap"
                    onClick={() => setConfirmingClean(false)}
                  >
                    Cancel
                  </Button>
                </span>
              ) : (
                <Button
                  type="button"
                  variant="outline"
                  title="Forget everything the service cached, then read the tracker again. Nothing changes in the tracker."
                  onClick={() => setConfirmingClean(true)}
                >
                  Clean all
                </Button>
              )}
            </div>
          ) : null}
          {stamp?.stale ? (
            <p role="status" className="text-s-retry">
              The tracker could not be reached, so this is the last list it gave. Refresh to try
              again.
            </p>
          ) : null}
          {refresh.isError || evict.isError ? (
            <p role="alert" className="text-s-fail">
              Could not reach the tracker: {errorMessage(refresh.error ?? evict.error)}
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
                  className={`${ROW} grid-cols-[16px_minmax(0,1fr)_auto] md:grid-cols-[16px_minmax(0,1fr)_auto_auto_auto] has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring ${
                    ticket.start_refusal
                      ? 'cursor-not-allowed opacity-80'
                      : 'cursor-pointer hover:bg-muted has-[:checked]:border-primary has-[:checked]:bg-muted'
                  }`}
                >
                  <input
                    type="radio"
                    name="ticket"
                    value={ticket.id}
                    checked={selected === ticket.id}
                    disabled={start.isPending || Boolean(ticket.start_refusal)}
                    onChange={() => {
                      setTicketId(ticket.id)
                      start.reset()
                    }}
                    className="accent-primary"
                  />
                  <Ticket ticketKey={ticket.key} title={ticket.title} />
                  {/* Always rendered so the columns line up; on a narrow screen it is the row's second line. */}
                  <span className="order-4 col-start-2 flex flex-wrap gap-x-2 empty:hidden md:order-none md:col-start-auto">
                    <>
                      {ticket.stale ? (
                        <Mark title="Not confirmed by the tracker: the last answer it gave">
                          cache only
                        </Mark>
                      ) : null}
                      {earlier.has(ticket.id) ? (
                        <Mark title="This ticket has a finished run">run before</Mark>
                      ) : null}
                    </>
                  </span>
                  <span className="hidden text-[11px] text-muted-foreground md:block">
                    {details(ticket)}
                  </span>
                  <ReadyBadge label={ticket.start_refusal ? 'Refused' : ticket.tracker_status} />
                  {ticket.start_refusal ? (
                    <p className="order-5 col-span-full pl-6 text-[11px] text-s-retry">
                      {ticket.start_refusal}
                    </p>
                  ) : null}
                </label>
              ))}
            </fieldset>
          ))}
          {hidden > 0 ? (
            <p className="text-[11px] text-muted-foreground">
              {hidden} more not shown. Pick a group or a sprint to narrow the list.
            </p>
          ) : null}
        </CardContent>
      </Card>

      <Card className="h-fit md:sticky md:top-6">
        <CardHeader>
          <CardTitle>Budget</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          {targetList && target ? (
            <div className="flex flex-col gap-1.5">
              <label className="label" htmlFor="run-target">
                Repo
              </label>
              <select
                id="run-target"
                value={target.id}
                disabled={start.isPending || storing}
                onChange={(e) => {
                  setTargetId(e.target.value)
                  setWorkdir('.')
                  start.reset()
                }}
                className={FIELD}
              >
                {targetList.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.write ? t.name : `${t.name} (read only)`}
                  </option>
                ))}
              </select>
              <label className="label" htmlFor="run-workdir">
                Working directory
              </label>
              <select
                id="run-workdir"
                value={workdir}
                disabled={start.isPending || storing || target.workdirs.length < 2}
                onChange={(e) => setWorkdir(e.target.value)}
                className={FIELD}
              >
                {target.workdirs.map((w) => (
                  <option key={w} value={w}>
                    {w === '.' ? 'whole repo' : w}
                  </option>
                ))}
              </select>
              <p className="text-[11px] text-muted-foreground">
                {target.write
                  ? 'The agent works in this folder and reads the repo for context.'
                  : 'A run cannot change this repo yet.'}
              </p>
            </div>
          ) : null}
          {pipelineList && pipeline ? (
            <div className="flex flex-col gap-1.5">
              <label className="label" htmlFor="run-pipeline">
                Pipeline
              </label>
              <select
                id="run-pipeline"
                value={pipeline.id}
                disabled={start.isPending || storing}
                onChange={(e) => {
                  setPipelineId(e.target.value)
                  start.reset()
                }}
                className={FIELD}
              >
                {pipelineList.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </div>
          ) : null}
          {templateList && specTemplate ? (
            <div className="flex flex-col gap-1.5">
              <label className="label" htmlFor="run-spec-template">
                Spec template
              </label>
              <select
                id="run-spec-template"
                value={specTemplate.id}
                disabled={start.isPending || storing}
                onChange={(e) => {
                  setSpecTemplateId(e.target.value)
                  start.reset()
                }}
                className={FIELD}
              >
                {templateList.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name}
                  </option>
                ))}
              </select>
              <label className="flex cursor-pointer items-start gap-2 text-[13px]">
                <input
                  type="checkbox"
                  checked={autoSpec}
                  disabled={start.isPending || storing}
                  onChange={(e) => {
                    setAutoSpec(e.target.checked)
                    start.reset()
                  }}
                  className="mt-0.5 accent-primary"
                />
                <span>
                  Auto mode
                  <span className="block text-[11px] text-muted-foreground">
                    The agent answers the decisions and accepts the spec once its confidence is high
                    enough. If it cannot, it stops and asks you.
                  </span>
                </span>
              </label>
            </div>
          ) : null}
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
          <div className="flex flex-col gap-1.5">
            <label className="label" htmlFor="claude-token">
              Claude token (optional)
            </label>
            <input
              id="claude-token"
              type="password"
              autoComplete="off"
              spellCheck={false}
              placeholder="sk-ant-oat..."
              value={token}
              disabled={start.isPending || storing}
              onChange={(e) => {
                setToken(e.target.value)
                setTokenError(null)
              }}
              className={`${FIELD} w-full min-w-0`}
            />
            <label className="label" htmlFor="claude-model">
              Model
            </label>
            <select
              id="claude-model"
              value={model}
              disabled={start.isPending || storing}
              onChange={(e) => setModel(e.target.value as ClaudeModel)}
              className={FIELD}
            >
              {CLAUDE_MODELS.map((m) => (
                <option key={m}>{m}</option>
              ))}
            </select>
            <label className="label" htmlFor="claude-effort">
              Reasoning effort
            </label>
            <select
              id="claude-effort"
              value={effort}
              disabled={start.isPending || storing}
              onChange={(e) => setEffort(e.target.value as ClaudeEffort | '')}
              className={FIELD}
            >
              <option value="">model default</option>
              {CLAUDE_EFFORTS.map((x) => (
                <option key={x}>{x}</option>
              ))}
            </select>
            <label className="label" htmlFor="run-owner">
              Run for (optional)
            </label>
            <input
              id="run-owner"
              type="text"
              autoComplete="off"
              maxLength={40}
              placeholder="a name for the usage"
              value={owner}
              disabled={start.isPending || storing}
              onChange={(e) => setOwner(e.target.value)}
              className={`${FIELD} w-full min-w-0`}
            />
            <p className="text-[11px] text-muted-foreground">
              With a token the run uses your Claude account. Without one it uses the shared model.
            </p>
            {held?.ticketId === selected && start.isError ? (
              <p className="text-[11px] text-muted-foreground">
                Your token is stored for one retry of this start, so leave the field empty and press
                Start again.
              </p>
            ) : null}
            {tokenError ? (
              <p role="alert" className="text-s-fail">
                {tokenError}
              </p>
            ) : null}
          </div>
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
          {pickedWarning ? (
            <div
              role="alert"
              aria-label="Start warning"
              className="flex flex-col gap-1 text-s-retry"
            >
              {pickedWarning.cacheOnly ? (
                <p>
                  This ticket is not confirmed by the tracker (it comes from the cache), so it might
                  already have been executed. You can still start it.
                </p>
              ) : null}
              {pickedWarning.runs.length > 0 ? (
                <p>
                  Already run {pickedWarning.runs.length}{' '}
                  {pickedWarning.runs.length === 1 ? 'time' : 'times'}.{' '}
                  <Link to={`/runs/${pickedWarning.runs[0].run_id}`} className="underline">
                    Latest run
                  </Link>
                </p>
              ) : null}
            </div>
          ) : null}
          <Button onClick={onStart} disabled={!canStart}>
            {start.isPending ? 'Starting...' : 'Start run'}
          </Button>
        </CardContent>
      </Card>
    </div>
  )
}
