export type RunState =
  | 'RUNNING' | 'AWAITING_ANSWER' | 'AWAITING_PLAN_APPROVAL' | 'AWAITING_MR_REVIEW' | 'PAUSED'
  | 'BUDGET_EXCEEDED' | 'FAILED' | 'CANCELLED' | 'COMPLETED' | 'UNKNOWN'

export type Step =
  | 'fetch_ticket' | 'plan' | 'answer' | 'approve_plan' | 'implement' | 'open_mr' | 'review_mr' | 'comment'

export type StepStatus = 'pending' | 'running' | 'retrying' | 'waiting' | 'done' | 'failed'

/** What the run page shows about a step beyond its status: the model, its tokens, and for a harness job its id and counts. */
export interface StepDetail {
  model?: string | null
  input_tokens?: number
  output_tokens?: number
  job_id?: string
  turns?: number
  tool_calls?: number
}

export interface StepRow {
  step: Step
  iteration: number
  status: StepStatus
  attempts: number
  started_at: string | null
  duration_ms: number | null
  tokens: number
  cost_usd: number
  last_error: string | null
  feedback: string | null
  detail?: StepDetail | null
  /** The question and answer pairs that caused this iteration. */
  answers: QuestionAnswer[] | null
}

export interface QuestionAnswer { question: string; answer: string }

export interface PhaseBudget { allowance: number; spent: number }

export interface Budget {
  preset: string
  total_tokens: number
  spent_tokens: number
  cost_usd: number
  phases: { plan: PhaseBudget; implement: PhaseBudget }
}

export interface FileChange { path: string; additions: number; deletions: number }

export type TicketStatus = 'ready' | 'running' | 'needs-input' | 'in-review' | 'done' | 'failed'

export type MrState = 'open' | 'merged' | 'closed'

export interface Question { id: string; text: string }

export type Gate =
  | { kind: 'questions'; asked_by: 'plan' | 'implement'; round: number; questions: Question[] }
  | { kind: 'plan'; plan_md: string; confidence: number }
  | { kind: 'mr'; mr_url: string; summary: string; files_changed: FileChange[]; commits: number }
  | { kind: 'budget'; phase: string; default_extend_tokens: number }

export type GateAction = 'answer' | 'approve_plan' | 'reject_plan' | 'approve_mr' | 'request_changes' | 'cancel'

export interface RunView {
  run_id: string
  state: RunState
  budget: Budget
  ticket: TicketSummary | null
  current_step: Step | null
  pause_requested: boolean
  pause: { reason: 'user' | 'rate_limit'; resume_after?: string } | null
  steps: StepRow[]
  gate: Gate | null
  retry: { step: Step; attempt: number; max_attempts: number; last_error: string; next_retry_at: string } | null
  mr: { id: string; url: string | null; branch: string; commits: number } | null
  result: { mr_url: string; comment_id: string } | null
  error: { step: Step; message: string } | null
  warnings: { kind: string; message: string }[]
  rate: { used: number; cap: number; llm_blocked_until: string | null } | null
  degraded: boolean
}

export interface RunSummary {
  run_id: string
  ticket_id: string
  ticket_key: string
  title: string
  state: RunState
  current_step: Step | null
  spent_tokens: number
  total_tokens: number
  cost_usd: number
  started_at: string | null
  updated_at: string | null
}

/** The neutral ticket every tracker maps to. What a tracker does not have is absent, and the UI hides it. */
export interface Ticket {
  id: string
  key: string
  title: string
  body: string
  url: string | null
  status: TicketStatus | null
  labels: string[]
  acceptance_criteria: string[]
  type?: string
  priority?: string
  project?: string
}

export type TicketSummary = Omit<Ticket, 'body' | 'acceptance_criteria'>

/** The answer of run-sync: the tracker and the pull request against what the run's state implies. */
export interface RunSync {
  in_sync: boolean
  reason?: string
  tracker: { status: TicketStatus | null; expected: TicketStatus | null; in_sync: boolean; url: string | null }
  mr: { state: MrState; expected: MrState; in_sync: boolean; url: string | null; head_sha: string; ci?: 'passing' | 'failing' | 'pending' } | null
  checked_at: string
}

export interface Profile {
  profile: 'live' | 'mock'
  tracker: string | null
  codehost: string | null
  harness: string | null
  model_plan: string | null
  model_implement: string | null
}

export type Preset = '100k' | '200k' | '400k'

// The agent resends the whole conversation on every model call, so a small edit costs tens of thousands of tokens.
export const PRESETS: Record<Preset, { plan: number; implement: number; total: number }> = {
  '100k': { plan: 10_000, implement: 90_000, total: 100_000 },
  '200k': { plan: 20_000, implement: 180_000, total: 200_000 },
  '400k': { plan: 40_000, implement: 360_000, total: 400_000 },
}

export type TraceKind = 'tool_call' | 'tool_result' | 'text'

/** One neutral entry of a harness job's trace. A tool_result names the seq of the call it answers in `ref`. */
export interface TraceEntry {
  seq: number
  kind: TraceKind
  tool: string | null
  category: 'read' | 'edit' | 'write' | 'bash' | 'search' | 'other' | null
  summary: string
  args: Record<string, string> | null
  result: string | null
  ok: boolean | null
  ts: number
  ref: number | null
}
