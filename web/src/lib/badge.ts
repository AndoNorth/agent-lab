import {
  Ban,
  CircleCheck,
  CircleDollarSign,
  CirclePause,
  CircleQuestionMark,
  CircleX,
  Hourglass,
  Loader,
  RefreshCw,
  WifiOff,
  type LucideIcon,
} from 'lucide-react'
import type { RunState } from '@/lib/types'

/**
 * One badge per state: a label, a colour token (`--s-*` in index.css, tuned per theme) and an icon, so colour is
 * never the only signal. The Running icon spins (see StateBadge), and the answer badge asks a question where an
 * approval waits with an hourglass.
 */
export interface BadgeSpec {
  label: string
  token: string
  icon: LucideIcon
}

export function badgeFor(state: RunState, retrying = false): BadgeSpec {
  if (state === 'RUNNING' && retrying)
    return { label: 'Retrying', token: '--s-retry', icon: RefreshCw }
  switch (state) {
    case 'RUNNING':
      return { label: 'Running', token: '--s-run', icon: Loader }
    case 'AWAITING_ANSWER':
      return { label: 'Waiting for your answer', token: '--s-wait', icon: CircleQuestionMark }
    case 'AWAITING_DECISIONS':
      return { label: 'Waiting for your decisions', token: '--s-wait', icon: CircleQuestionMark }
    case 'AWAITING_INVESTIGATION_APPROVAL':
    case 'AWAITING_SPEC_APPROVAL':
    case 'AWAITING_PLAN_APPROVAL':
    case 'AWAITING_MR_REVIEW':
      return { label: 'Waiting for approval', token: '--s-wait', icon: Hourglass }
    case 'PAUSED':
      return { label: 'Paused', token: '--s-pause', icon: CirclePause }
    case 'BUDGET_EXCEEDED':
      return { label: 'Budget exceeded', token: '--s-budget', icon: CircleDollarSign }
    case 'FAILED':
      return { label: 'Failed', token: '--s-fail', icon: CircleX }
    case 'CANCELLED':
      return { label: 'Cancelled', token: '--s-cancel', icon: Ban }
    case 'COMPLETED':
      return { label: 'Completed', token: '--s-done', icon: CircleCheck }
    case 'UNKNOWN':
      return { label: 'Offline', token: '--s-cancel', icon: WifiOff }
  }
}
