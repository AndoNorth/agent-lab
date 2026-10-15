import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from './api'
import type { GateAction, Preset, RunState, RunView } from './types'

const TERMINAL: RunState[] = ['FAILED', 'CANCELLED', 'COMPLETED']

export function isTerminal(state: RunState): boolean {
  return TERMINAL.includes(state)
}

// A structured API error is an answer, not a glitch: surface it at once and only retry network failures.
export function retryNetworkErrors(failureCount: number, error: unknown): boolean {
  return !(error instanceof ApiError) && failureCount < 2
}

export function useTickets() {
  return useQuery({ queryKey: ['tickets'], queryFn: api.tickets, retry: retryNetworkErrors })
}

export function useStartRun() {
  return useMutation({
    mutationFn: ({ ticketKey, preset }: { ticketKey: string; preset: Preset }) => api.startRun(ticketKey, preset),
  })
}

export function useRun(id: string) {
  return useQuery({
    queryKey: ['run', id],
    queryFn: () => api.run(id),
    retry: retryNetworkErrors,
    refetchInterval: (query) => (query.state.data && isTerminal(query.state.data.state) ? false : 2000),
  })
}

export function useAct(runId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({ action, feedback }: { action: GateAction; feedback?: string }) =>
      api.act(runId, action, feedback === undefined ? undefined : { feedback }),
    onSuccess: ({ state }) => {
      // Leave the waiting state at once, so a second click cannot send a conflicting action.
      client.setQueryData<RunView>(['run', runId], (view) => (view ? { ...view, state, gate: null } : view))
    },
    onSettled: () => client.invalidateQueries({ queryKey: ['run', runId] }),
  })
}
