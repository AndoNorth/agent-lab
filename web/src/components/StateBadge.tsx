import type { RunState } from '@/lib/types'
import { badgeFor } from '@/lib/badge'

export function StateBadge({ state, retrying }: { state: RunState; retrying?: boolean }) {
  const { label, token, icon: Icon } = badgeFor(state, retrying)

  return (
    <span
      data-state={state}
      className="inline-flex h-[22px] items-center whitespace-nowrap gap-1.5 rounded-[3px] border px-2 text-[10.5px] font-bold uppercase tracking-[0.04em]"
      style={{
        color: `var(${token})`,
        borderColor: `color-mix(in srgb, var(${token}) 40%, transparent)`,
        background: `color-mix(in srgb, var(${token}) 12%, transparent)`,
      }}
    >
      <Icon
        size={12}
        aria-hidden="true"
        className={state === 'RUNNING' && !retrying ? 'motion-safe:animate-spin' : undefined}
      />
      {label}
    </span>
  )
}
