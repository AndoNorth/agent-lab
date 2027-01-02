import { RefreshCw } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { StateBadge } from '@/components/StateBadge'
import { Button } from '@/components/ui/button'
import { actionError, feedbackCopy, gateActionsFor, waitingOnWhat } from '@/lib/actions'
import { errorMessage } from '@/lib/api'
import {
  BOARD_COLUMNS,
  buildBoard,
  DEFAULT_DONE_WINDOW,
  DONE_WINDOWS,
  type BoardCard,
  type DoneWindow,
} from '@/lib/board'
import { formatAge } from '@/lib/format'
import { useAct, useRun, useRuns, useTickets } from '@/lib/queries'
import { STEP_LABELS } from '@/lib/steps'
import { useNow } from '@/lib/useNow'
import { FlowStrip } from '@/features/resources/FlowStrip'
import { FeedbackDialog } from '@/features/run/FeedbackDialog'
import { runsByTicket } from '@/lib/startWarning'
import { CardActions, type Panel } from './CardActions'
import { ApprovePeek, ExtendPeek } from './Peek'
import { SidePanel } from './SidePanel'
import { StartPanel } from './StartPanel'

function tokens(card: BoardCard): string {
  const run = card.run
  if (!run || run.spent_tokens === null || run.total_tokens === null) return 'Tokens unknown'
  return `${run.spent_tokens.toLocaleString('en-US')} of ${run.total_tokens.toLocaleString('en-US')} tokens`
}

function CardBody({ card, now }: { card: BoardCard; now: number }) {
  const run = card.run
  const waiting = card.column === 'waiting'
  const done = card.column === 'done'
  return (
    <>
      <span className="min-w-0">
        <span className="font-semibold">{card.key}</span>
        <span className="ml-2">{card.title}</span>
      </span>
      {run ? (
        <>
          <span className="self-start">
            <StateBadge state={run.state} />
          </span>
          <span className="flex flex-col gap-0.5 text-[11px] text-muted-foreground">
            {run.current_step ? <span>At {STEP_LABELS[run.current_step]}</span> : null}
            <span>{run.cost_usd === null ? 'Cost unknown' : `$${run.cost_usd.toFixed(2)}`}</span>
            <span>{tokens(card)}</span>
            {card.since ? (
              <span className={waiting ? 'font-semibold text-foreground' : undefined}>
                {done ? 'Ended' : 'In column'} {formatAge(card.since, now)}
                {done && formatAge(card.since, now) !== 'just now' ? ' ago' : ''}
              </span>
            ) : null}
          </span>
        </>
      ) : (
        <span className="text-[11px] text-muted-foreground">No open run</span>
      )}
    </>
  )
}

function BoardCardView({
  card,
  now,
  notice,
  onOpen,
  onNotice,
}: {
  card: BoardCard
  now: number
  notice: string | undefined
  onOpen: (panel: Panel) => void
  onNotice: (id: string, message: string | null) => void
}) {
  return (
    <li
      data-card={card.key}
      data-column={card.column}
      className="flex flex-col gap-1.5 rounded-md border bg-card px-3 py-2.5"
      style={card.column === 'waiting' ? { borderColor: 'var(--s-wait)' } : undefined}
    >
      {/* A Ready issue has no run page, so its card opens the Start page, where a run begins. */}
      <Link
        to={card.run ? `/runs/${card.run.run_id}` : '/'}
        className="flex flex-col gap-1.5 rounded-sm hover:bg-muted focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
      >
        <CardBody card={card} now={now} />
      </Link>
      <CardActions card={card} onOpen={onOpen} onNotice={onNotice} />
      {notice ? (
        <p role="alert" className="text-s-fail">
          {notice}
        </p>
      ) : null}
    </li>
  )
}

/** The feedback dialog of the run page, opened from a card. */
function CardFeedback({
  panel,
  onClose,
  onNotice,
}: {
  panel: Extract<Panel, { kind: 'feedback' }>
  onClose: () => void
  onNotice: (id: string, message: string | null) => void
}) {
  const run = panel.card.run!
  const act = useAct(run.run_id)
  const read = useRun(run.run_id)
  // Only a view read after the dialog opened and while no send is in flight: a send sets the next state in the
  // cache before its refetch, and a view cached from an earlier peek may be stale.
  const view = read.isFetchedAfterMount && !act.isPending ? read.data : undefined
  // The run page hides Send back after the last rework, and a card cannot know that until the run is read.
  if (view && !gateActionsFor(view.state, view.gate).some((a) => a.action === panel.action)) {
    return (
      <SidePanel title="Nothing to send back" onClose={onClose}>
        <p role="status">
          {view.state === 'AWAITING_INVESTIGATION_APPROVAL'
            ? 'The findings were sent back as often as allowed. Approve them or cancel the run.'
            : view.state === 'AWAITING_SPEC_APPROVAL'
              ? 'The spec was sent back as often as allowed. Approve it or cancel the run.'
              : 'The run has moved on, so there is nothing to send back.'}
        </p>
      </SidePanel>
    )
  }
  return (
    <FeedbackDialog
      {...feedbackCopy(run.state, panel.action)}
      pending={act.isPending}
      error={act.isError ? actionError(act.error) : null}
      onSubmit={(feedback) => {
        onNotice(panel.card.id, null)
        act.mutate(
          { action: panel.action, feedback },
          {
            onSuccess: onClose,
            onError: (error) => onNotice(panel.card.id, actionError(error)),
          },
        )
      }}
      onCancel={onClose}
    />
  )
}

export function BoardPage() {
  const runs = useRuns()
  const tickets = useTickets()
  const now = useNow(30_000)
  const [window, setWindow] = useState<DoneWindow>(DEFAULT_DONE_WINDOW)
  const columns = buildBoard(tickets.data ?? [], runs.data ?? [], now, window)
  const [panel, setPanel] = useState<Panel | null>(null)
  // Kept here, not in the card, because a refused card moves to another column and is drawn again.
  const [notices, setNotices] = useState<Record<string, string>>({})
  const earlier = useMemo(() => runsByTicket(runs.data ?? []), [runs.data])
  const setNotice = (id: string, message: string | null) =>
    setNotices((all) => {
      const { [id]: _dropped, ...rest } = all
      return message === null ? rest : { ...rest, [id]: message }
    })
  const startTicket =
    panel?.kind === 'start'
      ? (tickets.data ?? []).find((t) => `ticket:${t.id}` === panel.card.id)
      : undefined
  const error = runs.error ?? tickets.error

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-[15px] font-bold">Board</h1>
        <Button
          variant="outline"
          onClick={() => {
            void runs.refetch()
            void tickets.refetch()
          }}
        >
          <RefreshCw size={14} aria-hidden="true" className="mr-1.5" />
          Refresh
        </Button>
      </div>
      <FlowStrip />
      {runs.isPending || tickets.isPending ? (
        <p className="text-muted-foreground">Loading the board...</p>
      ) : null}
      {error ? (
        <p role="alert" className="text-s-fail">
          Could not load the board: {errorMessage(error)}
        </p>
      ) : null}
      {/* Tickets alone would draw every issue in Ready, so the columns wait for the run list. */}
      {runs.data ? (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-5">
          {BOARD_COLUMNS.map((col) => (
            <section
              key={col.key}
              aria-label={col.label}
              data-column={col.key}
              className="flex min-w-0 flex-col gap-2 rounded-lg border border-border bg-muted/30 p-2"
            >
              <header className="flex items-center justify-between gap-2 px-1">
                <h2 className="text-[11px] font-bold uppercase tracking-[0.04em]">
                  {col.label}{' '}
                  <span
                    aria-label={`${columns[col.key].length} cards`}
                    className="text-muted-foreground"
                  >
                    {columns[col.key].length}
                  </span>
                </h2>
                {col.key === 'done' ? (
                  <select
                    aria-label="Show done from the last"
                    value={window}
                    onChange={(e) => setWindow(e.target.value as DoneWindow)}
                    className="h-6 rounded-md border border-border bg-card px-1 text-[11px]"
                  >
                    {DONE_WINDOWS.map((w) => (
                      <option key={w.key} value={w.key}>
                        {w.label}
                      </option>
                    ))}
                  </select>
                ) : null}
              </header>
              <ul aria-label={`${col.label} cards`} className="flex flex-col gap-2">
                {columns[col.key].map((card) => (
                  <BoardCardView
                    key={card.id}
                    card={card}
                    now={now}
                    notice={notices[card.id]}
                    onOpen={setPanel}
                    onNotice={setNotice}
                  />
                ))}
              </ul>
              {columns[col.key].length === 0 ? (
                <p className="px-1 text-[11px] text-muted-foreground">Nothing here.</p>
              ) : null}
            </section>
          ))}
        </div>
      ) : null}
      {panel?.kind === 'start' && startTicket ? (
        <SidePanel
          key={`start-${panel.card.id}`}
          title={`Start ${panel.card.key}`}
          onClose={() => setPanel(null)}
        >
          <StartPanel ticket={startTicket} earlier={earlier} onStarted={() => setPanel(null)} />
        </SidePanel>
      ) : null}
      {panel?.kind === 'peek' && panel.card.run ? (
        <SidePanel
          key={`peek-${panel.card.id}`}
          title={`Review the ${waitingOnWhat(panel.card.run.state)} of ${panel.card.key}`}
          onClose={() => setPanel(null)}
        >
          <ApprovePeek
            runId={panel.card.run.run_id}
            action={panel.action}
            label={panel.label}
            onSend={() => setNotice(panel.card.id, null)}
            onDone={() => setPanel(null)}
            onError={(message) => setNotice(panel.card.id, message)}
          />
        </SidePanel>
      ) : null}
      {panel?.kind === 'extend' && panel.card.run ? (
        <SidePanel
          key={`extend-${panel.card.id}`}
          title={`Extend the budget of ${panel.card.key}`}
          onClose={() => setPanel(null)}
        >
          <ExtendPeek runId={panel.card.run.run_id} />
        </SidePanel>
      ) : null}
      {panel?.kind === 'feedback' && panel.card.run ? (
        <CardFeedback
          key={panel.card.id}
          panel={panel}
          onClose={() => setPanel(null)}
          onNotice={setNotice}
        />
      ) : null}
    </div>
  )
}
