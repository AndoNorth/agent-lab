export type RunState =
  | 'RUNNING'
  | 'AWAITING_ANSWER'
  | 'AWAITING_INVESTIGATION_APPROVAL'
  | 'AWAITING_DECISIONS'
  | 'AWAITING_SPEC_APPROVAL'
  | 'AWAITING_PLAN_APPROVAL'
  | 'AWAITING_MR_REVIEW'
  | 'PAUSED'
  | 'BUDGET_EXCEEDED'
  | 'FAILED'
  | 'CANCELLED'
  | 'COMPLETED'
  | 'UNKNOWN'

export type Step =
  | 'fetch_ticket'
  | 'preflight'
  | 'prepare'
  | 'baseline'
  | 'investigate'
  | 'approve_investigation'
  | 'shape'
  | 'answer_decisions'
  | 'approve_spec'
  | 'plan'
  | 'answer'
  | 'approve_plan'
  | 'implement'
  | 'open_mr'
  | 'watch_ci'
  | 'review_mr'
  | 'comment'

export type StepStatus =
  | 'pending'
  | 'running'
  | 'retrying'
  | 'waiting'
  | 'done'
  | 'failed'
  | 'skipped'

export interface CiCheck {
  name: string
  state: 'passing' | 'failing' | 'pending'
}

/** What the run page shows about a step beyond its status: the model, its tokens, and for a harness job its id and counts. */
export interface StepDetail {
  model?: string | null
  /** The reasoning effort the step ran with, absent when the model's default applied. */
  effort?: string
  /** The merge request's CI when the watch step looked: passing, failing, none or timeout, and the fix attempts used so far. */
  ci?: string
  fix_attempts?: number
  /** The code host's checks when the watch step looked, and a link to the pipeline or the failing check. */
  checks?: CiCheck[]
  pipeline_url?: string | null
  input_tokens?: number
  output_tokens?: number
  cache_read_tokens?: number
  cache_creation_tokens?: number
  job_id?: string
  turns?: number
  tool_calls?: number
  /** Why a step was skipped: a tracker that is read-only answers a write with a skip, not a failure. */
  skipped?: string | null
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

export interface QuestionAnswer {
  question: string
  answer: string
}

export interface PhaseBudget {
  allowance: number
  spent: number
}

export interface Budget {
  preset: string
  total_tokens: number
  spent_tokens: number
  cost_usd: number
  phases: { plan: PhaseBudget; implement: PhaseBudget }
  /** How many cache-read tokens count as one against the allowances. Absent on a run that counted them in full. */
  cache_reads_per_token?: number
}

export interface FileChange {
  path: string
  additions: number
  deletions: number
}

export type TicketStatus = 'ready' | 'running' | 'needs-input' | 'in-review' | 'done' | 'failed'

export type MrState = 'open' | 'merged' | 'closed'

export interface Question {
  id: string
  text: string
}

export type Size = 'small' | 'medium' | 'large'

/** A reference to a stored artifact. The gate carries this, and the text is fetched when it is shown. */
export interface ArtifactRef {
  name: string
  version: number
  sha256: string
}

export interface ArtifactVersion extends ArtifactRef {
  size: number
  writer: 'session' | 'engine'
  step: string
  job_id: string
  at: number
}

export interface ArtifactEntry {
  name: string
  current: number
  versions: ArtifactVersion[]
}

export interface ArtifactContent extends ArtifactVersion {
  content: string
}

export type Gate =
  | { kind: 'questions'; asked_by: 'plan' | 'implement'; round: number; questions: Question[] }
  | { kind: 'investigation'; artifact: ArtifactRef; reworks_left: number }
  | {
      kind: 'decisions'
      round: number
      rounds_left: number
      open: string[]
      artifacts: ArtifactRef[]
    }
  | {
      kind: 'spec'
      open: string[]
      /** The closed ask and agent decisions a person may ask again. Absent on a run stored before Reopen existed. */
      reopenable?: string[]
      revisions_left: number
      artifacts: ArtifactRef[]
      baseline?: Baseline
      /** What is wrong with the spec's factory block. Approval is refused while any remain. */
      problems: string[]
      /** What the reviewer should know about the factory block, such as an unregistered domain. Never blocks. */
      warnings?: string[]
      /** Other runs in flight that share a domain with this spec. A warning only. */
      overlaps: { run_id: string; domains: string[] }[]
    }
  | { kind: 'plan'; plan_md: string; confidence: number; baseline?: Baseline }
  | { kind: 'mr'; mr_url: string; summary: string; files_changed: FileChange[]; commits: number }
  | {
      kind: 'budget'
      phase: string
      spent: number
      allowance: number
      default_extend_tokens: number
    }

/** What the baseline step found on the run's base commit. Present at a gate only when the run has the step. */
export interface Baseline {
  status: 'complete' | 'incomplete' | 'none' | 'unavailable'
  /** Checks that ran and failed on the base. */
  red?: number
  total?: number
  /** The commands that did not pass. */
  failing?: string[]
  reused?: boolean
  /** Why there is no baseline, for `none` and `unavailable`. */
  reason?: string
}

/** One option of a decision, with what choosing it costs. */
export interface DecisionOption {
  id: string
  label: string
  tradeoff?: string
}

/** One question the shaping session put to the person. An answered decision comes back `closed`. */
export interface Decision {
  id: string
  title: string
  why?: string
  options: DecisionOption[]
  recommended: string
  /** One line on why the recommendation is made, folded under the card. */
  reason?: string
  status: 'open' | 'held' | 'closed'
  answer?: string | null
  /** A picture the session drew to help choose, stored as its own artifact. */
  visual?: { artifact: string }
}

/** One decision of `spec.json`: who settles it, what it scored and how it stands. */
export interface SpecDecision {
  id: string
  title: string
  tier: 'ask' | 'agent' | 'fact'
  status: 'open' | 'held' | 'closed'
  score: number
  rank?: number | null
  options?: DecisionOption[]
  recommended?: string | null
  reason?: string
  answer?: string | null
  answered_by?: 'person' | 'agent' | null
  citation?: string | null
  reopens?: number
  /** The superpowers template's approaches decision, which a person is always asked. */
  approaches?: boolean
}

/** One figure of the spec: the draw.io source the shaper drew and the image the engine exported from it. */
export interface SpecFigure {
  id: string
  title: string
  source: string
  image: string
  /** The source differs from the parent version's, so it was redrawn in this round. */
  changed?: boolean
}

/** What a person wrote on a selected figure, which the shaper answers by redrawing it. */
export interface FigureNote {
  figure_id: string
  text: string
}

/** The engine's `spec.json`, of which the web app reads the decisions and figures. Every round stores a version. */
export interface SpecFile {
  version: number
  parent?: number | null
  decisions: SpecDecision[]
  figures?: SpecFigure[]
}

export interface DecisionsFile {
  destination: string
  decisions: Decision[]
}

/** What a person answered for one decision: an option, or their own words. */
export interface DecisionAnswer {
  decision_id: string
  option_id: string | null
  text: string | null
  kept_recommendation: boolean
}

export type GateAction =
  | 'answer'
  | 'approve_investigation'
  | 'answer_decisions'
  | 'reopen_decisions'
  | 'approve_spec'
  | 'approve_plan'
  | 'reject_plan'
  | 'approve_mr'
  | 'request_changes'
  | 'extend_budget'
  | 'pause'
  | 'resume'
  | 'restart'
  | 'cancel'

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
  retry: {
    step: Step
    attempt: number
    max_attempts: number | null
    last_error: string
    next_retry_at: string | null
  } | null
  mr: { id: string; url: string | null; branch: string; commits: number } | null
  /** `comment_id` is null when the tracker is read-only and the comment was skipped. */
  result: { mr_url: string; comment_id: string | null } | null
  error: { step: Step; message: string } | null
  warnings: { kind: string; message: string }[]
  /** The tracker writes a read-only tracker skipped. They are not faults. */
  skipped: { kind: string; message: string; wanted?: string }[]
  rate: { used: number; cap: number; llm_blocked_until: string | null } | null
  degraded: boolean
  /** The pipeline the run started with. `spec_template` is set on a pipeline that shapes. Null is the built-in flow. */
  pipeline?: { id?: string; name?: string; spec_template?: string } | null
  /** True when the run was started with the person's own Claude token. The token is never in the view. */
  own_claude_token: boolean
  /** A label for who the run is for. It is not an identity: nothing authenticates it. */
  owner?: string | null
}

export interface RunSummary {
  run_id: string
  ticket_id: string
  ticket_key: string
  title: string
  state: RunState
  current_step: Step | null
  /** Null when the worker is offline and the run cannot be read. */
  spent_tokens: number | null
  total_tokens: number | null
  cost_usd: number | null
  started_at: string | null
  updated_at: string | null
  /** When the current step began. `updated_at` is the start time of an open run, so a wait is counted from this. */
  step_started_at: string | null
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
  /** The team that owns the ticket, when the tracker has teams (JIRA): the Start page groups by it. */
  team?: string
  /** The tracker's own word for the ticket's state, such as JIRA's `To Do`, shown as it is so a person can compare it with the board. */
  tracker_status?: string
  /** True when the tracker is read-only: the agent never writes to it, and a person moves the ticket. */
  read_only?: boolean
  /** When the list this ticket came in was read from the tracker, and whether a cache served it. */
  read_at?: string
  cached?: boolean
  /** True when the tracker could not be reached and this is the last answer it gave. */
  stale?: boolean
  /** Why a run cannot start from this ticket, in words a person reads, such as an issue by someone with no standing in the repo. */
  start_refusal?: string
}

export type TicketSummary = Omit<Ticket, 'body' | 'acceptance_criteria'>

/** The answer of run-sync: the tracker and the pull request against what the run's state implies. */
export interface RunSync {
  in_sync: boolean
  reason?: string
  tracker: {
    status: TicketStatus | null
    expected: TicketStatus | null
    in_sync: boolean
    url: string | null
    read_only?: boolean
  }
  mr: {
    state: MrState
    expected: MrState
    in_sync: boolean
    url: string | null
    head_sha: string
    ci?: 'passing' | 'failing' | 'pending'
  } | null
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

/** A repo a run can work in. The wrapper serves these without project paths or mirror names. */
export interface Target {
  id: string
  name: string
  kind: 'sandbox' | 'real'
  workdirs: string[]
  write: boolean
  /** The pipeline a run on this repo uses by default, when the registry names one. */
  pipeline?: string
}

/** A pipeline the Start page offers: the runnable ones the wrapper loaded from the workspace. */
export interface PipelineChoice {
  id: string
  name: string
  /** The pipeline has a shaping phase, so the person may pick a spec template and auto mode. */
  shapes?: boolean
  /** The template the pipeline follows unless the person picks another. */
  spec_template?: string
}

/** A spec template the Start page offers for a shaping pipeline. */
export interface SpecTemplateChoice {
  id: string
  name: string
}

export interface TargetList {
  default: string
  targets: Target[]
  pipelines?: PipelineChoice[]
  default_pipeline?: string | null
  spec_templates?: SpecTemplateChoice[]
}

export const CLAUDE_MODELS = ['haiku', 'sonnet', 'opus'] as const
export type ClaudeModel = (typeof CLAUDE_MODELS)[number]

// The wrapper validates the same list. An empty choice leaves the model's own default.
export const CLAUDE_EFFORTS = ['low', 'medium', 'high', 'xhigh', 'max'] as const
export type ClaudeEffort = (typeof CLAUDE_EFFORTS)[number]

export type Preset = '100k' | '200k' | '400k'

// The wrapper's presets (python/ticket_agent/budget.py), shown on the Start page. A plan with a Claude token is a Claude
// Code session like implement, so the plan gets 30 percent.
export const PRESETS: Record<Preset, { plan: number; implement: number; total: number }> = {
  '100k': { plan: 30_000, implement: 70_000, total: 100_000 },
  '200k': { plan: 60_000, implement: 140_000, total: 200_000 },
  '400k': { plan: 120_000, implement: 280_000, total: 400_000 },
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

/** The run-start cap and the shared inference limit, as `GET /rate` reports them. */
export interface Rate {
  used: number
  cap: number
  window_s: number
  resets_in_s: number
  llm_blocked_until: string | null
  window_tokens: number
  tpm_limit: number | null
  /** The worker or the gateway is not answering, so the numbers are what Temporal alone could say. */
  degraded?: boolean
}

export type FailureTarget = 'llm' | 'tracker' | 'codehost'
export type FailureMode = '429' | '403_rate_limit' | '500' | '503' | 'timeout'

/** One failure rule of the mock services: the next `count` calls, or every call until cleared. */
export interface FailureRule {
  target: FailureTarget
  mode: FailureMode
  count: number | null
  until_cleared: boolean
}

/** What the Dev drawer shows. The mock-only parts are absent on the live profile. */
export interface DevConfig {
  profile: 'live' | 'mock'
  tpm_limit: number | null
  max_concurrent: number | null
  window_tokens: number | null
  blocked_until: string | null
  links: { temporal_ui: string | null; n8n: string | null }
  failures?: FailureRule[] | null
  latency_ms?: Record<FailureTarget, number> | null
}

/** What a tracker lets the page choose between. Empty lists mean there is nothing to choose, so no selector shows. */
export interface TrackerViews {
  groups: string[]
  sprints: string[]
  default_group: string | null
  default_sprint: string | null
}

/** The page's choice of view. Unset fields mean the tracker's own default. */
export interface TicketView {
  group?: string
  sprint?: string
}

/** One number as the metrics API answers it. `partial` means part of what it covers has no data, so it reads as missing and never as zero. */
export interface Metric<T = number> {
  value: T | null
  unit: string
  better: 'up' | 'down' | 'neither'
  source: string
  partial: boolean
}

/** A step row of `GET /webhook/run-metrics`, the same step rows the run view holds, as the metrics index stored them. */
export interface MetricsStep {
  step: Step
  iteration: number
  status: StepStatus
  attempts: number
  started_at: string | null
  duration_ms: number | null
  tokens: number
  cost_usd: number
  last_error: string | null
  job_id: string | null
  ledger_input_tokens: number | null
  ledger_output_tokens: number | null
}

/** `GET /webhook/run-metrics?id=`: one run from the metrics index, or from its live view when the run is in flight. */
export interface RunMetrics {
  run_id: string
  outcome: string
  source: 'run_json' | 'step_rows'
  recorded_at: string | null
  steps: MetricsStep[]
  gate_waits: { step: Step; iteration: number; duration_ms: number }[]
  tokens: Metric
  cost_usd: Metric
  ledger: { input_tokens: Metric; output_tokens: Metric } | null
  /** The peak CPU and memory of the run's sampled scopes, or null when the sampler stored none for it. */
  resource_peak: ResourcePeak | null
  /** `online` while the host sampler has reported within the last minute. */
  sampler: 'online' | 'offline'
}

export interface ResourcePeak {
  cpu_pct: Metric
  mem_bytes: Metric
  /** How the sampler measured it: `scope` for a systemd scope, `workdir` for processes working in the run's folder. */
  methods: string[]
}

/** A metric that also names the window it covers, as `GET /webhook/metrics?group=summary` answers it. */
export type WindowedMetric = Metric & { window: string }

/** The five windows `GET /webhook/metrics` accepts. */
export type MetricsWindow = '1h' | '24h' | '7d' | '30d' | '90d'

/** `GET /webhook/metrics?group=summary`: the headline numbers of the flow and cost groups. */
export interface MetricsSummary {
  window: string
  flow: {
    runs_in_flight: WindowedMetric
    first_pass_success: WindowedMetric
    send_backs_per_run: WindowedMetric
  }
  cost: {
    tokens: WindowedMetric
    cost_usd: WindowedMetric
    cost_per_run: WindowedMetric
  }
}

/** One gate's or step's duration over the window. */
export interface StepDuration {
  step: Step
  rows: number
  p50_ms: Metric
  p90_ms: Metric
  total_ms?: Metric
}

/** `GET /webhook/metrics?group=flow`. Only the fields the web app reads are typed. */
export interface MetricsFlow {
  window: string
  runs: Metric
  runs_in_flight: Record<'running' | 'waiting_on_you' | 'in_review' | 'unknown' | 'total', Metric>
  first_pass_success: Metric & { ended_runs?: number }
  send_backs: { total: Metric; per_run: Metric }
  gate_waits: StepDuration[]
}

/** `GET /webhook/metrics?group=cost`. Only the fields the web app reads are typed. */
export interface MetricsCost {
  window: string
  cost_usd: Metric
  cost_per_run: Metric
  /** The mean cost of the runs that merged, the same value the monthly snapshot holds. */
  cost_per_merged_pr: Metric & { merged_prs: number }
}

/** `GET /webhook/metrics?group=resources`. Only the fields the strip reads are typed. */
export interface MetricsResources {
  window: string
  /** `offline` means the host has not reported lately, so every resource number is a gap. */
  sampler: 'online' | 'offline'
  last_report_at: string | null
  factory: { cpu_share: Metric; memory_share: Metric }
  claude_share: Metric & { factory_tokens: number; other_tokens: number }
}
