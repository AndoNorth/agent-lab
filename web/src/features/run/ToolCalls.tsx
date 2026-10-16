import {
  ChevronDown,
  ChevronRight,
  FilePlus,
  FileText,
  MessageSquare,
  Pencil,
  Search,
  Terminal,
  Wrench,
} from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { errorMessage } from '@/lib/api'
import { STEP_LABELS } from '@/lib/steps'
import { useTrace } from '@/lib/queries'
import type { StepRow, TraceEntry } from '@/lib/types'
import { cn } from '@/lib/utils'

const ICONS = {
  read: FileText,
  edit: Pencil,
  write: FilePlus,
  bash: Terminal,
  search: Search,
  other: Wrench,
} as const

function Disclosure({
  label,
  open,
  onToggle,
  children,
  className,
}: {
  label: ReactNode
  open: boolean
  onToggle: () => void
  children: ReactNode
  className?: string
}) {
  const Chevron = open ? ChevronDown : ChevronRight
  return (
    <div className={className}>
      <button
        type="button"
        aria-expanded={open}
        onClick={onToggle}
        className="flex w-full items-center gap-2 rounded-sm px-1 py-1 text-left hover:bg-muted/50 focus-visible:outline-2 focus-visible:outline-ring"
      >
        <Chevron size={12} aria-hidden="true" className="shrink-0 text-muted-foreground" />
        {label}
      </button>
      {open ? children : null}
    </div>
  )
}

interface Item {
  call: TraceEntry
  result: TraceEntry | null
}

/** A call with the result that answers it, and the agent's own remarks between them as notes. */
function arrange(entries: TraceEntry[]): (Item | TraceEntry)[] {
  const results = new Map(
    entries.filter((e) => e.kind === 'tool_result' && e.ref !== null).map((e) => [e.ref, e]),
  )
  const rows: (Item | TraceEntry)[] = []
  for (const entry of entries) {
    if (entry.kind === 'tool_call')
      rows.push({ call: entry, result: results.get(entry.seq) ?? null })
    else if (entry.kind === 'text') rows.push(entry)
  }
  return rows
}

function Block({ title, text }: { title: string; text: string }) {
  return (
    <div>
      <div className="label mb-0.5">{title}</div>
      <pre className="max-h-48 overflow-auto whitespace-pre-wrap break-words rounded-md border border-border bg-background p-2 text-[11px]">
        {text}
      </pre>
    </div>
  )
}

function Call({ item, running }: { item: Item; running: boolean }) {
  const [open, setOpen] = useState(false)
  const { call, result } = item
  const Icon = ICONS[call.category ?? 'other']
  const args = Object.entries(call.args ?? {})
  const failed = result?.ok === false
  return (
    <li>
      <Disclosure
        open={open}
        onToggle={() => setOpen(!open)}
        label={
          <>
            <Icon size={12} aria-hidden="true" className="shrink-0 text-muted-foreground" />
            <span className="min-w-0 flex-1 truncate" title={call.summary}>
              {call.summary}
            </span>
            <span
              className={cn(
                'shrink-0 text-[11px]',
                failed ? 'text-s-fail' : 'text-muted-foreground',
              )}
            >
              {result === null ? (running ? 'running' : 'no result') : failed ? 'failed' : 'ok'}
            </span>
          </>
        }
      >
        <div className="ml-5 flex flex-col gap-2 py-1">
          {args.length > 0 ? (
            <Block
              title="Arguments"
              text={args.map(([key, value]) => `${key}: ${value}`).join('\n')}
            />
          ) : null}
          {result?.result ? (
            <Block title={failed ? 'Error' : 'Output'} text={result.result} />
          ) : null}
          {result === null ? (
            <p className="text-[11px] text-muted-foreground">No output yet.</p>
          ) : null}
        </div>
      </Disclosure>
    </li>
  )
}

function Note({ entry }: { entry: TraceEntry }) {
  const [open, setOpen] = useState(false)
  return (
    <li>
      <Disclosure
        open={open}
        onToggle={() => setOpen(!open)}
        label={
          <>
            <MessageSquare
              size={12}
              aria-hidden="true"
              className="shrink-0 text-muted-foreground"
            />
            <span className="min-w-0 flex-1 truncate italic" title={entry.summary}>
              {entry.summary}
            </span>
          </>
        }
      >
        <div className="ml-5 py-1">
          {entry.result ? <Block title="Agent said" text={entry.result} /> : null}
        </div>
      </Disclosure>
    </li>
  )
}

/**
 * The tool calls of one harness job, folded. Opening the list fetches the trace from the runner (through the wrapper),
 * and keeps following it while the step runs. Each call opens to its arguments and its truncated output.
 */
export function ToolCalls({ runId, row }: { runId: string; row: StepRow }) {
  const [open, setOpen] = useState(false)
  const running = row.status === 'running' || row.status === 'retrying'
  const trace = useTrace(runId, row.step, row.iteration, open, running)
  const detail = row.detail
  const rows = arrange(trace.data?.entries ?? [])
  const known = detail?.tool_calls ?? (trace.data ? rows.filter((r) => 'call' in r).length : null)
  const title = `${STEP_LABELS[row.step]}${row.iteration > 1 ? ` #${row.iteration}` : ''}`
  return (
    <Card>
      <CardHeader>
        <CardTitle>Agent activity</CardTitle>
        <span className="text-[11px] text-muted-foreground">
          {title}
          {detail?.model ? ` · ${detail.model}` : ''}
          {detail?.turns ? ` · ${detail.turns} ${detail.turns === 1 ? 'turn' : 'turns'}` : ''}
        </span>
      </CardHeader>
      <CardContent className="p-2">
        <Disclosure
          open={open}
          onToggle={() => setOpen(!open)}
          label={
            <span className="font-semibold">Tool calls{known !== null ? ` (${known})` : ''}</span>
          }
        >
          <div className="mt-1">
            {trace.isPending ? (
              <p className="px-1 text-muted-foreground">Loading the tool calls...</p>
            ) : null}
            {trace.isError ? (
              <p role="alert" className="px-1 text-s-fail">
                Could not load the tool calls: {errorMessage(trace.error)}
              </p>
            ) : null}
            {trace.data && rows.length === 0 ? (
              <p className="px-1 text-muted-foreground">No tool calls yet.</p>
            ) : null}
            {rows.length > 0 ? (
              <ol aria-label="Tool calls" className="flex flex-col">
                {rows.map((r) =>
                  'call' in r ? (
                    <Call key={r.call.seq} item={r} running={running} />
                  ) : (
                    <Note key={r.seq} entry={r} />
                  ),
                )}
              </ol>
            ) : null}
          </div>
        </Disclosure>
      </CardContent>
    </Card>
  )
}
