import type { GateAction, Preset, RunState, RunSummary, RunView, Ticket } from './types'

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
  tickets: () => request<Ticket[]>('/webhook/tickets'),
  startRun: (ticketKey: string, preset: Preset) =>
    request<{ run_id: string }>('/webhook/runs', {
      method: 'POST',
      body: JSON.stringify({ ticket_key: ticketKey, budget_preset: preset }),
    }),
  runs: () => request<RunSummary[]>('/webhook/runs'),
  run: (id: string) => request<RunView>(`/webhook/run?id=${encodeURIComponent(id)}`),
  act: (runId: string, action: GateAction, payload?: { feedback: string }) =>
    request<{ state: RunState }>('/webhook/run-action', {
      method: 'POST',
      body: JSON.stringify({ run_id: runId, action, payload }),
    }),
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    const body = error.body as { error?: string | { message?: string } } | string | null
    if (typeof body === 'string') return body.slice(0, 200)
    if (typeof body?.error === 'string') return body.error
    if (body?.error?.message) return body.error.message
    return `The server answered ${error.status}`
  }
  return error instanceof Error ? error.message : 'Something went wrong'
}
