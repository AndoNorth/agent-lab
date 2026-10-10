import { useMutation, useQuery } from '@tanstack/react-query'
import { api, ApiError } from './api'
import type { Preset, RunState } from './types'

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
