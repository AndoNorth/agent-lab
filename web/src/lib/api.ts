import type {
  DevConfig,
  FailureMode,
  FailureRule,
  FailureTarget,
  ArtifactContent,
  ArtifactEntry,
  DecisionAnswer,
  FigureNote,
  GateAction,
  Preset,
  Profile,
  Rate,
  MetricsCost,
  MetricsFlow,
  MetricsResources,
  MetricsSummary,
  MetricsWindow,
  RunMetrics,
  RunState,
  RunSummary,
  RunSync,
  RunView,
  Size,
  TargetList,
  TicketSummary,
  TicketView,
  TrackerViews,
  TraceEntry,
} from './types'

export class ApiError extends Error {
  constructor(
    public status: number,
    public body: unknown,
  ) {
    super(`request failed with status ${status}`)
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, { headers: { 'Content-Type': 'application/json' }, ...init })
  const text = await response.text()
  let body: unknown = null
  if (text) {
    try {
      body = JSON.parse(text)
    } catch {
      body = text
    }
  }
  if (!response.ok) throw new ApiError(response.status, body)
  return body as T
}

const SECRET_USES = 8
const SECRET_TTL_S = 3600

interface MetricGroups {
  summary: MetricsSummary
  flow: MetricsFlow
  cost: MetricsCost
  resources: MetricsResources
}

export const api = {
  profile: () => request<Profile>('/webhook/profile'),
  tickets: (view: TicketView = {}, refresh = false) => {
    const q = new URLSearchParams()
    if (view.group) q.set('group', view.group)
    if (view.sprint) q.set('sprint', view.sprint)
    if (refresh) q.set('refresh', 'true')
    const query = q.toString()
    return request<TicketSummary[]>(`/webhook/tickets${query ? `?${query}` : ''}`)
  },
  trackerViews: () => request<TrackerViews>('/webhook/tracker-views'),
  /** Forget what the tracker service cached, for one ticket or for all. Nothing changes in the tracker. */
  evictTickets: (ticketId?: string) =>
    request<{ evicted: number }>('/webhook/tracker-cache-evict', {
      method: 'POST',
      body: JSON.stringify({ ticket_id: ticketId ?? null }),
    }),
  targets: () => request<TargetList>('/webhook/targets'),
  /** Holds a per-run Claude token in the wrapper for the plan session, the implement step and the feedback rounds. */
  postSecret: (value: string) =>
    request<{ handle: string; expires_in_s: number }>('/webhook/secrets', {
      method: 'POST',
      body: JSON.stringify({ value, uses: SECRET_USES, ttl_s: SECRET_TTL_S }),
    }),
  startRun: (
    ticketId: string,
    preset: Preset,
    opts?: {
      secretHandle?: string
      claudeModel?: string
      claudeEffort?: string
      target?: string
      workdir?: string
      owner?: string
      pipeline?: string
      specTemplate?: string
      autoSpec?: boolean
    },
  ) =>
    request<{ run_id: string }>('/webhook/runs', {
      method: 'POST',
      body: JSON.stringify({
        ticket_id: ticketId,
        budget_preset: preset,
        secret_handle: opts?.secretHandle,
        claude_model: opts?.claudeModel,
        claude_effort: opts?.claudeEffort,
        target: opts?.target,
        workdir: opts?.workdir,
        owner: opts?.owner,
        pipeline: opts?.pipeline,
        spec_template: opts?.specTemplate,
        auto_spec: opts?.autoSpec,
      }),
    }),
  runs: () => request<RunSummary[]>('/webhook/runs'),
  run: (id: string) => request<RunView>(`/webhook/run?id=${encodeURIComponent(id)}`),
  /** One run from the metrics index. It answers for an ended run whose workflow is gone, where `run` answers 404. */
  runMetrics: (id: string) =>
    request<RunMetrics>(`/webhook/run-metrics?id=${encodeURIComponent(id)}`),
  /** One group of the metrics API, read through the webhook, over a window. */
  metrics: <G extends keyof MetricGroups>(group: G, window: MetricsWindow) =>
    request<MetricGroups[G]>(`/webhook/metrics?group=${group}&window=${window}`),
  runTrace: (id: string, step: string, iteration: number) =>
    request<{ entries: TraceEntry[] }>(
      `/webhook/run-trace?id=${encodeURIComponent(id)}&step=${encodeURIComponent(step)}&iteration=${iteration}`,
    ),
  runSync: (id: string) => request<RunSync>(`/webhook/run-sync?id=${encodeURIComponent(id)}`),
  reapplyStatus: (id: string) =>
    request<RunSync>('/webhook/run-sync', { method: 'POST', body: JSON.stringify({ run_id: id }) }),
  rate: () => request<Rate>('/webhook/rate'),
  devConfig: () => request<DevConfig>('/webhook/dev/config'),
  injectFailure: (rule: {
    target: FailureTarget
    mode: FailureMode
    count?: number
    until_cleared?: boolean
  }) =>
    request<{ failures: FailureRule[] }>('/webhook/dev/failures', {
      method: 'POST',
      body: JSON.stringify(rule),
    }),
  clearFailures: () =>
    request<{ failures: FailureRule[] }>('/webhook/dev/failures', {
      method: 'POST',
      body: JSON.stringify({ clear: true }),
    }),
  setLatency: (target: FailureTarget, ms: number) =>
    request<{ latency_ms: Record<FailureTarget, number> }>('/webhook/dev/latency', {
      method: 'POST',
      body: JSON.stringify({ target, ms }),
    }),
  resetLatency: () =>
    request<{ latency_ms: Record<FailureTarget, number> }>('/webhook/dev/latency', {
      method: 'POST',
      body: JSON.stringify({ reset: true }),
    }),
  setTokenWindow: (tokensPerMinute: number) =>
    request<{ tpm_limit: number }>('/webhook/dev/llm-limit', {
      method: 'POST',
      body: JSON.stringify({ tokens_per_minute: tokensPerMinute }),
    }),
  resetData: (force = false) =>
    request<{ status: string }>('/webhook/dev/reset', {
      method: 'POST',
      body: JSON.stringify({ force }),
    }),
  /** The artifacts a run's stages stored, with every version. */
  artifacts: (runId: string) =>
    request<{ run_id: string; artifacts: ArtifactEntry[] }>(
      `/webhook/run-artifact?id=${encodeURIComponent(runId)}`,
    ),
  artifact: (runId: string, name: string, version?: number) =>
    request<ArtifactContent>(artifactUrl(runId, name, version)),
  act: (
    runId: string,
    action: GateAction,
    payload?:
      | { feedback: string; size?: Size }
      | { size: Size }
      | { answers: { id: string; text: string }[] }
      | { answers: DecisionAnswer[]; figure_notes?: FigureNote[] }
      | { decisions: string[] }
      | { tokens: number },
  ) =>
    request<{ state: RunState }>('/webhook/run-action', {
      method: 'POST',
      body: JSON.stringify({ run_id: runId, action, payload }),
    }),
}

/** Where a stored artifact is read, which is also its download link. */
export function artifactUrl(runId: string, name: string, version?: number): string {
  const v = version === undefined ? '' : `&version=${version}`
  return `/webhook/run-artifact?id=${encodeURIComponent(runId)}&name=${encodeURIComponent(name)}${v}`
}

/** The run that already holds a ticket, when starting a second one was refused with 409 ticket_busy. */
export function busyRunId(error: unknown): string | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null
  const body = error.body as { error?: string; run_id?: string } | null
  return body?.error === 'ticket_busy' && typeof body.run_id === 'string' ? body.run_id : null
}

/** The number of runs still going, when Reset data was refused with 409 runs_active. */
export function activeRuns(error: unknown): number | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null
  const body = error.body as { error?: string; active?: number | null } | null
  return body?.error === 'runs_active' ? (body.active ?? 0) : null
}

/** Minutes and seconds as a person reads them: "45s", "3 min", "1 h 5 min". */
export function formatWait(seconds: number): string {
  const s = Math.max(1, Math.round(seconds))
  if (s < 60) return `${s}s`
  if (s < 3600) return `${Math.ceil(s / 60)} min`
  return `${Math.floor(s / 3600)} h ${Math.ceil((s % 3600) / 60)} min`
}

/**
 * Why a start was refused by a guardrail, in the words the Start page shows, or null for any other error.
 * The cap and the numbers come from the refusal itself, so the page says what was hit and when it clears.
 */
export function startRefusal(error: unknown): string | null {
  if (!(error instanceof ApiError)) return null
  const body = error.body as {
    error?: string
    used?: number
    cap?: number
    retry_after_s?: number
  } | null
  if (error.status === 429 && body?.error === 'rate_cap') {
    return `Run cap reached: ${body.used} of ${body.cap} runs started in the last hour. The next slot frees up in ${formatWait(body.retry_after_s ?? 0)}.`
  }
  if (error.status === 429 && body?.error === 'llm_limit') {
    return `The shared inference limit is reached, so no run can start for ${formatWait(body.retry_after_s ?? 0)}.`
  }
  if (error.status === 503 && body?.error === 'worker_unavailable') {
    return 'The worker is offline, so nothing was started. Runs already going are safe.'
  }
  return null
}

/** What each error code of the wrapper API means, in the words a person reads. A code is never shown as it is. */
const PLAIN_ERRORS: Record<string, string> = {
  worker_unavailable: 'The worker is offline, so nothing was changed. Runs already going are safe.',
  runner_unavailable:
    'The agent runner is not answering, so the agent cannot start work right now.',
  not_found: 'That was not found.',
  invalid_state: 'That no longer applies to the run as it is now.',
  ticket_busy: 'This ticket already has a run in progress.',
  rate_limited: 'The shared inference limit has not reset yet.',
  rate_cap: 'The hourly run cap is reached.',
  llm_limit: 'The shared inference limit is reached.',
  runs_active: 'Runs are still going.',
  mock_only: 'This only works on the mock profile.',
  forbidden: 'The server refused the request.',
  'invalid request body': 'The request was not valid.',
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    const body = error.body as
      | { error?: string | { message?: string }; message?: string }
      | string
      | null
    if (typeof body === 'string') return body.slice(0, 200)
    // A refusal such as harness_refused explains itself in `message`, which reads better than its error code.
    if (typeof body?.message === 'string' && body.message) return body.message
    if (typeof body?.error === 'string') {
      // An unknown snake_case code is an identifier and not a sentence, so it falls through to the status.
      return (
        PLAIN_ERRORS[body.error] ??
        (/^[a-z0-9_]+$/.test(body.error) ? statusText(error.status) : body.error)
      )
    }
    if (body?.error?.message) return body.error.message
    return statusText(error.status)
  }
  return error instanceof Error ? error.message : 'Something went wrong'
}

function statusText(status: number): string {
  return `The server answered ${status}`
}
