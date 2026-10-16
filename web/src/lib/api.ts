import type { GateAction, Preset, Profile, RunState, RunSummary, RunSync, RunView, TicketSummary, TraceEntry } from './types'

export class ApiError extends Error {
  constructor(public status: number, public body: unknown) {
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

export const api = {
  profile: () => request<Profile>('/webhook/profile'),
  tickets: () => request<TicketSummary[]>('/webhook/tickets'),
  startRun: (ticketId: string, preset: Preset) =>
    request<{ run_id: string }>('/webhook/runs', {
      method: 'POST',
      body: JSON.stringify({ ticket_id: ticketId, budget_preset: preset }),
    }),
  runs: () => request<RunSummary[]>('/webhook/runs'),
  run: (id: string) => request<RunView>(`/webhook/run?id=${encodeURIComponent(id)}`),
  runTrace: (id: string, step: string, iteration: number) =>
    request<{ entries: TraceEntry[] }>(
      `/webhook/run-trace?id=${encodeURIComponent(id)}&step=${encodeURIComponent(step)}&iteration=${iteration}`,
    ),
  runSync: (id: string) => request<RunSync>(`/webhook/run-sync?id=${encodeURIComponent(id)}`),
  reapplyStatus: (id: string) =>
    request<RunSync>('/webhook/run-sync', { method: 'POST', body: JSON.stringify({ run_id: id }) }),
  act: (runId: string, action: GateAction, payload?: { feedback: string } | { answers: { id: string; text: string }[] }) =>
    request<{ state: RunState }>('/webhook/run-action', {
      method: 'POST',
      body: JSON.stringify({ run_id: runId, action, payload }),
    }),
}

/** The run that already holds a ticket, when starting a second one was refused with 409 ticket_busy. */
export function busyRunId(error: unknown): string | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null
  const body = error.body as { error?: string; run_id?: string } | null
  return body?.error === 'ticket_busy' && typeof body.run_id === 'string' ? body.run_id : null
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    const body = error.body as { error?: string | { message?: string }; message?: string } | string | null
    if (typeof body === 'string') return body.slice(0, 200)
    // A refusal such as harness_refused explains itself in `message`, which reads better than its error code.
    if (typeof body?.message === 'string' && body.message) return body.message
    if (typeof body?.error === 'string') return body.error
    if (body?.error?.message) return body.error.message
    return `The server answered ${error.status}`
  }
  return error instanceof Error ? error.message : 'Something went wrong'
}
