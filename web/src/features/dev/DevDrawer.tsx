import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { activeRuns, errorMessage } from '@/lib/api'
import { formatClock } from '@/lib/format'
import { useDevActions, useDevConfig } from '@/lib/queries'
import type { DevConfig, FailureMode, FailureTarget } from '@/lib/types'

const TARGETS: FailureTarget[] = ['llm', 'tracker', 'codehost']
const MODES: FailureMode[] = ['429', '403_rate_limit', '500', '503', 'timeout']
type DrawerProps = { data: DevConfig; actions: ReturnType<typeof useDevActions> }
const field = 'h-7 rounded-md border border-border bg-background px-2'

/** A non-modal panel that makes each guardrail happen on demand. Failure injection and data reset exist on the mock profile only. */
export function DevDrawer({ onClose }: { onClose: () => void }) {
  const config = useDevConfig(true)
  const actions = useDevActions()
  const data = config.data
  const mock = data?.profile === 'mock'

  return (
    <aside
      role="dialog"
      aria-label="Dev drawer"
      className="fixed inset-0 z-20 flex flex-col gap-4 overflow-y-auto bg-card p-4 md:inset-auto md:top-[49px] md:right-0 md:h-[calc(100vh-49px)] md:w-[340px] md:border-l md:border-border md:shadow-lg"
    >
      <div className="flex items-center justify-between">
        <h2 className="font-bold">Dev drawer</h2>
        <Button variant="outline" onClick={onClose}>
          Close
        </Button>
      </div>
      {config.isPending ? <p className="text-muted-foreground">Loading...</p> : null}
      {config.isError ? (
        <p role="alert" className="text-s-fail">
          Could not load the Dev API: {errorMessage(config.error)}
        </p>
      ) : null}
      {data ? (
        <>
          <TokenWindow data={data} actions={actions} />
          {mock ? (
            <Failures data={data} actions={actions} />
          ) : (
            <p className="text-[11px] text-muted-foreground">
              Failure injection and data reset only exist on the mock profile.
            </p>
          )}
          {mock ? <Latency data={data} actions={actions} /> : null}
          {mock ? <ResetData actions={actions} /> : null}
          <section className="flex flex-col gap-1">
            <h3 className="label">Inspect</h3>
            {data.links.temporal_ui ? (
              <a
                className="underline"
                href={data.links.temporal_ui}
                target="_blank"
                rel="noreferrer"
              >
                Temporal UI
              </a>
            ) : null}
            {data.links.n8n ? (
              <a
                className="underline"
                href={`${data.links.n8n}/home/executions`}
                target="_blank"
                rel="noreferrer"
              >
                n8n executions
              </a>
            ) : null}
          </section>
        </>
      ) : null}
    </aside>
  )
}

function TokenWindow({ data, actions }: DrawerProps) {
  const [tpm, setTpm] = useState('')
  const valid = /^\d+$/.test(tpm) && Number(tpm) > 0
  return (
    <section className="flex flex-col gap-2">
      <h3 className="label">Inference limit</h3>
      <p className="text-[11px] text-muted-foreground">
        {(data?.window_tokens ?? 0).toLocaleString()} of{' '}
        {data?.tpm_limit ? data.tpm_limit.toLocaleString() : 'no limit'} tokens used in the last
        minute
        {data?.blocked_until ? `, blocked until ${formatClock(data.blocked_until)}` : ''}
      </p>
      <form
        className="flex gap-2"
        onSubmit={(event) => {
          event.preventDefault()
          if (valid) actions.tokenWindow.mutate(Number(tpm))
        }}
      >
        <input
          aria-label="Tokens per minute"
          inputMode="numeric"
          placeholder="tokens per minute"
          value={tpm}
          onChange={(e) => setTpm(e.target.value)}
          className={`${field} min-w-0 flex-1`}
        />
        <Button type="submit" disabled={!valid || actions.tokenWindow.isPending}>
          Set
        </Button>
      </form>
    </section>
  )
}

function Failures({ data, actions }: DrawerProps) {
  const [target, setTarget] = useState<FailureTarget>('llm')
  const [mode, setMode] = useState<FailureMode>('503')
  const [until, setUntil] = useState(false)
  const [count, setCount] = useState('3')
  const rules = data?.failures ?? []
  const n = Number(count)
  const valid = until || (Number.isInteger(n) && n > 0)
  return (
    <section className="flex flex-col gap-2">
      <h3 className="label">Failure injection</h3>
      <div className="flex gap-2">
        <select
          aria-label="Failure target"
          value={target}
          onChange={(e) => setTarget(e.target.value as FailureTarget)}
          className={field}
        >
          {TARGETS.map((t) => (
            <option key={t}>{t}</option>
          ))}
        </select>
        <select
          aria-label="Failure mode"
          value={mode}
          onChange={(e) => setMode(e.target.value as FailureMode)}
          className={`${field} flex-1`}
        >
          {MODES.map((m) => (
            <option key={m}>{m}</option>
          ))}
        </select>
      </div>
      <div className="flex items-center gap-2">
        <label className="flex items-center gap-1">
          <input
            type="radio"
            name="inject-length"
            checked={!until}
            onChange={() => setUntil(false)}
            className="accent-primary"
          />
          next
        </label>
        <input
          aria-label="Failure count"
          inputMode="numeric"
          disabled={until}
          value={count}
          onChange={(e) => setCount(e.target.value)}
          className={`${field} w-14`}
        />
        <span>calls</span>
        <label className="ml-auto flex items-center gap-1">
          <input
            type="radio"
            name="inject-length"
            checked={until}
            onChange={() => setUntil(true)}
            className="accent-primary"
          />
          until cleared
        </label>
      </div>
      <div className="flex gap-2">
        <Button
          disabled={!valid || actions.inject.isPending}
          onClick={() =>
            actions.inject.mutate(
              until ? { target, mode, until_cleared: true } : { target, mode, count: n },
            )
          }
        >
          Inject
        </Button>
        <Button
          variant="outline"
          disabled={rules.length === 0 || actions.clear.isPending}
          onClick={() => actions.clear.mutate()}
        >
          Clear all
        </Button>
      </div>
      {actions.inject.isError ? (
        <p role="alert" className="text-s-fail">
          {errorMessage(actions.inject.error)}
        </p>
      ) : null}
      <ul aria-label="Active failure rules" className="flex flex-col gap-0.5 text-[11px]">
        {rules.length === 0 ? (
          <li className="text-muted-foreground">No failures injected.</li>
        ) : null}
        {rules.map((r) => (
          <li key={`${r.target}-${r.mode}`}>
            {r.target} {r.mode}: {r.until_cleared ? 'until cleared' : `${r.count} more`}
          </li>
        ))}
      </ul>
    </section>
  )
}

function Latency({ data, actions }: DrawerProps) {
  const latency = data?.latency_ms
  return (
    <section className="flex flex-col gap-2">
      <h3 className="label">Latency</h3>
      {TARGETS.map((t) => (
        <label key={t} className="grid grid-cols-[72px_1fr_56px] items-center gap-2">
          <span>{t}</span>
          <input
            type="range"
            min={0}
            max={10000}
            step={250}
            value={latency?.[t] ?? 0}
            aria-label={`${t} latency`}
            onChange={(e) => actions.latency.mutate({ target: t, ms: Number(e.target.value) })}
            className="accent-primary"
          />
          <span className="text-right tabular-nums">{latency?.[t] ?? 0} ms</span>
        </label>
      ))}
      <div>
        <Button variant="outline" onClick={() => actions.resetLatency.mutate()}>
          Reset latency
        </Button>
      </div>
    </section>
  )
}

function ResetData({ actions }: Pick<DrawerProps, 'actions'>) {
  const [confirming, setConfirming] = useState(false)
  const running = activeRuns(actions.reset.error)
  return (
    <section className="flex flex-col gap-2">
      <h3 className="label">Reset data</h3>
      <p className="text-[11px] text-muted-foreground">
        Puts the mock tracker and code host back to their seed data.
      </p>
      {running !== null ? (
        <p role="alert" className="text-s-fail">
          {running} run{running === 1 ? ' is' : 's are'} still going. Resetting now strands them.
        </p>
      ) : null}
      {confirming || running !== null ? (
        <div className="flex gap-2">
          <Button
            onClick={() =>
              actions.reset.mutate(running !== null, { onSuccess: () => setConfirming(false) })
            }
          >
            {running !== null ? 'Reset anyway' : 'Confirm reset'}
          </Button>
          <Button
            variant="outline"
            onClick={() => {
              setConfirming(false)
              actions.reset.reset()
            }}
          >
            Cancel
          </Button>
        </div>
      ) : (
        <div>
          <Button variant="outline" onClick={() => setConfirming(true)}>
            Reset data
          </Button>
        </div>
      )}
    </section>
  )
}
