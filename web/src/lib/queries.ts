import { useMutation, useQuery } from '@tanstack/react-query'
import { api } from './api'
import type { Preset, RunState } from './types'

const TERMINAL: RunState[] = ['FAILED', 'CANCELLED', 'COMPLETED']

export function isTerminal(state: RunState): boolean {
  return TERMINAL.includes(state)
}

export function useTickets() {
  return useQuery({ queryKey: ['tickets'], queryFn: api.tickets })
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
    refetchInterval: (query) => (query.state.data && isTerminal(query.state.data.state) ? false : 2000),
  })
}
