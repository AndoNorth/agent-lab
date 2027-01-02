import { Link } from 'react-router-dom'
import type { StartWarningFacts } from '@/lib/startWarning'

export function Mark({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <span
      title={title}
      className="whitespace-nowrap rounded-[3px] border border-s-retry/50 px-1 text-[10px] font-bold uppercase tracking-[0.04em] text-s-retry"
    >
      {children}
    </span>
  )
}

export function StartWarning({ warning }: { warning: StartWarningFacts }) {
  return (
    <div role="alert" aria-label="Start warning" className="flex flex-col gap-1 text-s-retry">
      {warning.cacheOnly ? (
        <p>
          This ticket is not confirmed by the tracker (it comes from the cache), so it might already
          have been executed. You can still start it.
        </p>
      ) : null}
      {warning.runs.length > 0 ? (
        <p>
          Already run {warning.runs.length} {warning.runs.length === 1 ? 'time' : 'times'}.{' '}
          <Link to={`/runs/${warning.runs[0].run_id}`} className="underline">
            Latest run
          </Link>
        </p>
      ) : null}
    </div>
  )
}
