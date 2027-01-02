import { RefreshCw } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { StateBadge } from '@/components/StateBadge'
import { Button } from '@/components/ui/button'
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
import { useRuns, useTickets } from '@/lib/queries'
import { STEP_LABELS } from '@/lib/steps'
import { useNow } from '@/lib/useNow'
import { cn } from '@/lib/utils'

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

function BoardCardView({ card, now }: { card: BoardCard; now: number }) {
  const className = cn(
    'flex flex-col gap-1.5 rounded-md border bg-card px-3 py-2.5 hover:bg-muted focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring',
  )
  return (
    <li data-card={card.key} data-column={card.column}>
      {/* A Ready issue has no run page, so its card opens the Start page, where a run begins. */}
      <Link
        to={card.run ? `/runs/${card.run.run_id}` : '/'}
        className={className}
        // Inline because the unlayered border-color rule in index.css beats every Tailwind border colour.
        style={card.column === 'waiting' ? { borderColor: 'var(--s-wait)' } : undefined}
      >
        <CardBody card={card} now={now} />
      </Link>
    </li>
  )
}

export function BoardPage() {
  const runs = useRuns()
  const tickets = useTickets()
  const now = useNow(30_000)
  const [window, setWindow] = useState<DoneWindow>(DEFAULT_DONE_WINDOW)
  const columns = buildBoard(tickets.data ?? [], runs.data ?? [], now, window)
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
                  <BoardCardView key={card.id} card={card} now={now} />
                ))}
              </ul>
              {columns[col.key].length === 0 ? (
                <p className="px-1 text-[11px] text-muted-foreground">Nothing here.</p>
              ) : null}
            </section>
          ))}
        </div>
      ) : null}
    </div>
  )
}
