import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Button } from '@/components/ui/button'
import { actionError, cardActionsFor, type CardAction } from '@/lib/actions'
import type { BoardCard } from '@/lib/board'
import { useAct } from '@/lib/queries'
import type { GateAction } from '@/lib/types'

export type Panel =
  | { kind: 'start'; card: BoardCard }
  | { kind: 'peek'; card: BoardCard; action: GateAction; label: string }
  | { kind: 'extend'; card: BoardCard }
  | { kind: 'feedback'; card: BoardCard; action: GateAction }

/** The buttons of a card. They sit beside the card's link, never inside it, and none approves or starts by itself. */
export function CardActions({
  card,
  onOpen,
  onNotice,
}: {
  card: BoardCard
  onOpen: (panel: Panel) => void
  onNotice: (id: string, message: string | null) => void
}) {
  const run = card.run
  const act = useAct(run?.run_id ?? '')
  const [asking, setAsking] = useState(false)
  const actions = cardActionsFor(run?.state ?? null)
  if (actions.length === 0) return null

  // A refused action (409, the run moved on) says so on the card; useAct has already asked the list to refresh.
  function send(action: GateAction) {
    onNotice(card.id, null)
    act.mutate(
      { action },
      {
        onSuccess: () => setAsking(false),
        onError: (error) => {
          setAsking(false)
          onNotice(card.id, actionError(error))
        },
      },
    )
  }

  function button(spec: CardAction) {
    const name = `${spec.label} ${card.key}`
    switch (spec.kind) {
      case 'start':
        return (
          <Button
            key={spec.label}
            aria-label={name}
            onClick={() => onOpen({ kind: 'start', card })}
          >
            {spec.label}
          </Button>
        )
      case 'peek':
        return (
          <Button
            key={spec.label}
            aria-label={name}
            onClick={() => onOpen({ kind: 'peek', card, action: spec.action, label: spec.label })}
          >
            {spec.label}…
          </Button>
        )
      case 'feedback':
        return (
          <Button
            key={spec.label}
            variant="outline"
            aria-label={name}
            onClick={() => onOpen({ kind: 'feedback', card, action: spec.action })}
          >
            {spec.label}
          </Button>
        )
      case 'answer':
        return (
          <Link
            key={spec.label}
            aria-label={name}
            to={`/runs/${run?.run_id}#action`}
            className="inline-flex h-7 items-center rounded-md border border-primary bg-primary px-3 text-[11px] font-semibold uppercase tracking-[0.04em] text-primary-foreground hover:opacity-90"
          >
            {spec.label}
          </Link>
        )
      case 'act':
        return (
          <Button
            key={spec.label}
            variant="outline"
            aria-label={name}
            disabled={act.isPending}
            onClick={() => send(spec.action)}
          >
            {spec.label}
          </Button>
        )
      case 'cancel':
        return (
          <Button
            key={spec.label}
            variant="outline"
            aria-label={name}
            disabled={act.isPending}
            onClick={() => setAsking(true)}
          >
            {spec.label}
          </Button>
        )
      case 'extend':
        return (
          <Button
            key={spec.label}
            variant="outline"
            aria-label={name}
            onClick={() => onOpen({ kind: 'extend', card })}
          >
            {spec.label}
          </Button>
        )
    }
  }

  if (asking) {
    return (
      <div
        role="group"
        aria-label={`Confirm cancel ${card.key}`}
        className="flex flex-wrap items-center gap-2"
      >
        <span>Stop this run?</span>
        <Button
          variant="outline"
          className="border-s-fail text-s-fail"
          disabled={act.isPending}
          onClick={() => send('cancel')}
        >
          Yes, cancel it
        </Button>
        <Button variant="outline" disabled={act.isPending} onClick={() => setAsking(false)}>
          Keep it
        </Button>
      </div>
    )
  }
  return <div className="flex flex-wrap gap-2">{actions.map(button)}</div>
}
