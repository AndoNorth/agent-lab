import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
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

export function useProfile() {
  return useQuery({ queryKey: ['profile'], queryFn: api.profile, retry: retryNetworkErrors, staleTime: 60_000 })
}

export function useStartRun() {
  return useMutation({
    mutationFn: ({ ticketId, preset }: { ticketId: string; preset: Preset }) => api.startRun(ticketId, preset),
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

/** The tool-call trace of a step's harness job. It is fetched when the list is opened, and followed while the step runs. */
export function useTrace(runId: string, step: string, iteration: number, enabled: boolean, live: boolean) {
  return useQuery({
    queryKey: ['trace', runId, step, iteration],
    queryFn: () => api.runTrace(runId, step, iteration),
    enabled,
    retry: retryNetworkErrors,
    refetchInterval: live ? 2000 : false,
  })
}

export function useAct(runId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({ action, feedback, answers }: { action: GateAction; feedback?: string; answers?: { id: string; text: string }[] }) =>
      api.act(runId, action, answers ? { answers } : feedback === undefined ? undefined : { feedback }),
    onSuccess: ({ state }) => {
      // Leave the waiting state at once, so a second click cannot send a conflicting action.
      client.setQueryData<RunView>(['run', runId], (view) => (view ? { ...view, state, gate: null } : view))
    },
    onSettled: () => client.invalidateQueries({ queryKey: ['run', runId] }),
  })
}

// run-sync calls the tracker and the code host, so it is polled far more slowly than the run itself.
export const SYNC_POLL_MS = 20_000

/**
 * The Tracker and MR check for a run. It refetches when the run changes state or gets its pull request,
 * because that is when the tracker is expected to have changed, and otherwise every 20 seconds.
 */
export function useRunSync(runId: string, state: RunState, mrId: string | null) {
  const query = useQuery({
    queryKey: ['run-sync', runId],
    queryFn: () => api.runSync(runId),
    retry: retryNetworkErrors,
    refetchInterval: SYNC_POLL_MS,
  })
  const { refetch } = query
  const mounted = useRef(false)
  useEffect(() => {
    // The first fetch is the query's own, so the effect only reacts to later changes.
    if (!mounted.current) {
      mounted.current = true
      return
    }
    void refetch()
  }, [state, mrId, refetch])
  return query
}

export function useReapplyStatus(runId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () => api.reapplyStatus(runId),
    onSuccess: (sync) => client.setQueryData(['run-sync', runId], sync),
  })
}
