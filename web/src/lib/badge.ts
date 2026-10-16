import {
  Ban,
  CheckCircle2,
  CircleDollarSign,
  Hourglass,
  Loader,
  Pause,
  RefreshCw,
  WifiOff,
  XCircle,
  type LucideIcon,
} from 'lucide-react'
import type { RunState } from '@/lib/types'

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
      return { label: 'Waiting for your answer', token: '--s-wait', icon: Hourglass }
    case 'AWAITING_PLAN_APPROVAL':
    case 'AWAITING_MR_REVIEW':
      return { label: 'Waiting for approval', token: '--s-wait', icon: Hourglass }
    case 'PAUSED':
      return { label: 'Paused', token: '--s-pause', icon: Pause }
    case 'BUDGET_EXCEEDED':
      return { label: 'Budget exceeded', token: '--s-budget', icon: CircleDollarSign }
    case 'FAILED':
      return { label: 'Failed', token: '--s-fail', icon: XCircle }
    case 'CANCELLED':
      return { label: 'Cancelled', token: '--s-cancel', icon: Ban }
    case 'COMPLETED':
      return { label: 'Completed', token: '--s-done', icon: CheckCircle2 }
    case 'UNKNOWN':
      return { label: 'Offline', token: '--s-cancel', icon: WifiOff }
  }
}
