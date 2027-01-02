import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import { api, ApiError } from './api'
import type {
  Size,
  FailureMode,
  MetricsWindow,
  FailureTarget,
  DecisionAnswer,
  FigureNote,
  GateAction,
  Preset,
  ResourcePeak,
  RunMetrics,
  RunState,
  RunSummary,
  RunView,
  TicketView,
} from './types'

// FAILED waits for a restart, so it is polled like any other open run.
const TERMINAL: RunState[] = ['CANCELLED', 'COMPLETED']

export function isTerminal(state: RunState): boolean {
  return TERMINAL.includes(state)
}

// A structured API error is an answer, not a glitch: surface it at once and only retry network failures.
export function retryNetworkErrors(failureCount: number, error: unknown): boolean {
  return !(error instanceof ApiError) && failureCount < 2
}

export function useTickets(view: TicketView = {}) {
  return useQuery({
    queryKey: ['tickets', view],
    queryFn: () => api.tickets(view),
    retry: retryNetworkErrors,
  })
}

/** The groups and sprints the tracker offers. They follow its configuration, so they are read once per page load. */
export function useTrackerViews() {
  return useQuery({
    queryKey: ['tracker-views'],
    queryFn: api.trackerViews,
    retry: retryNetworkErrors,
    staleTime: Infinity,
  })
}

/** Read the tracker once past its cache and replace the list on screen with the answer. */
export function useRefreshTickets(view: TicketView) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () => api.tickets(view, true),
    onSuccess: (data) => client.setQueryData(['tickets', view], data),
  })
}

/** Drop stale tickets from the tracker service's cache, then read the list again. */
export function useEvictTickets(view: TicketView) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (ticketId?: string) => api.evictTickets(ticketId),
    onSuccess: () => client.invalidateQueries({ queryKey: ['tickets', view] }),
  })
}

/** The repos a run can work in. They only change with a deploy, so they are read once per page load. */
export function useTargets() {
  return useQuery({
    queryKey: ['targets'],
    queryFn: api.targets,
    retry: retryNetworkErrors,
    staleTime: Infinity,
  })
}

/** The run list: the 50 most recent runs and every run still open. A slow poll, because the list is a place to find a run. */
export function useRuns() {
  return useQuery({
    queryKey: ['runs'],
    queryFn: api.runs,
    retry: retryNetworkErrors,
    refetchInterval: 5000,
  })
}

export function useProfile() {
  return useQuery({
    queryKey: ['profile'],
    queryFn: api.profile,
    retry: retryNetworkErrors,
    staleTime: 60_000,
  })
}

export function useStartRun() {
  const client = useQueryClient()
  return useMutation({
    // The variables stay in the mutation cache, so they carry a secret handle and never the token itself.
    mutationFn: ({
      ticketId,
      preset,
      secretHandle,
      claudeModel,
      claudeEffort,
      target,
      workdir,
      owner,
      pipeline,
      specTemplate,
      autoSpec,
    }: {
      ticketId: string
      preset: Preset
      secretHandle?: string
      claudeModel?: string
      claudeEffort?: string
      target?: string
      workdir?: string
      owner?: string
      pipeline?: string
      specTemplate?: string
      autoSpec?: boolean
    }) => {
      const opts = {
        ...(secretHandle === undefined
          ? {}
          : { secretHandle, claudeModel, ...(claudeEffort ? { claudeEffort } : {}) }),
        ...(target === undefined ? {} : { target, workdir }),
        ...(owner === undefined ? {} : { owner }),
        ...(pipeline === undefined ? {} : { pipeline }),
        ...(specTemplate === undefined ? {} : { specTemplate }),
        ...(autoSpec ? { autoSpec } : {}),
      }
      return Object.keys(opts).length === 0
        ? api.startRun(ticketId, preset)
        : api.startRun(ticketId, preset, opts)
    },
    // A started or refused (busy) ticket now has an open run, so the home rows and the Runs count follow at once.
    onSettled: () =>
      Promise.all([
        client.invalidateQueries({ queryKey: ['runs'] }),
        client.invalidateQueries({ queryKey: ['tickets'] }),
      ]),
  })
}

export function useRun(id: string) {
  return useQuery({
    queryKey: ['run', id],
    queryFn: () => api.run(id),
    retry: retryNetworkErrors,
    refetchInterval: (query) =>
      query.state.data && isTerminal(query.state.data.state) ? false : 2000,
  })
}

/** A run's metrics, read once: the run page asks only when the run view is gone, and the answer of an ended run does not change. */
export function useRunMetrics(id: string, enabled = true) {
  return useQuery<RunMetrics>({
    queryKey: ['run-metrics', id],
    queryFn: () => api.runMetrics(id),
    enabled,
    staleTime: Infinity,
    retry: retryNetworkErrors,
  })
}

/** A run's sampled CPU and memory peak. A run in flight is re-read, since its peak can still rise. */
export function useRunPeak(id: string, state: RunState | undefined) {
  const inFlight = state !== undefined && !isTerminal(state)
  return useQuery<RunMetrics, Error, ResourcePeak | null>({
    queryKey: ['run-peak', id],
    queryFn: () => api.runMetrics(id),
    // Asked only once the run view exists: a run whose workflow is gone is read through useRunMetrics.
    enabled: state !== undefined,
    select: (answer) => answer?.resource_peak ?? null,
    refetchInterval: inFlight ? 15_000 : false,
    staleTime: inFlight ? 0 : Infinity,
    retry: retryNetworkErrors,
  })
}

/** The tool-call trace of a step's harness job. It is fetched when the list is opened, and followed while the step runs. */
export function useTrace(
  runId: string,
  step: string,
  iteration: number,
  enabled: boolean,
  live: boolean,
) {
  return useQuery({
    queryKey: ['trace', runId, step, iteration],
    queryFn: () => api.runTrace(runId, step, iteration),
    enabled,
    retry: retryNetworkErrors,
    refetchInterval: live ? 2000 : false,
  })
}

/** What a run's stages stored. It follows the run, since a rerun adds a version. */
export function useArtifacts(runId: string, live: boolean) {
  return useQuery({
    queryKey: ['artifacts', runId],
    queryFn: () => api.artifacts(runId),
    retry: retryNetworkErrors,
    refetchInterval: live ? 5000 : false,
  })
}

/** One stored version. A version never changes, so it is fetched once. */
export function useArtifact(runId: string, name: string, version: number, enabled = true) {
  return useQuery({
    enabled,
    queryKey: ['artifact', runId, name, version],
    queryFn: () => api.artifact(runId, name, version),
    retry: retryNetworkErrors,
    staleTime: Infinity,
  })
}

/** The newest stored copy of a decision's visual. It is read again only when the decisions version changes. */
export function useVisual(runId: string, name: string, decisionsVersion: number) {
  return useQuery({
    queryKey: ['visual', runId, name, decisionsVersion],
    queryFn: () => api.artifact(runId, name),
    retry: retryNetworkErrors,
    staleTime: Infinity,
  })
}

/** The newest stored image of a figure. The engine re-exports a redrawn figure, so it is read again per spec version. */
export function useFigure(runId: string, name: string, specVersion: number) {
  return useQuery({
    queryKey: ['figure', runId, name, specVersion],
    queryFn: () => api.artifact(runId, name),
    retry: retryNetworkErrors,
    staleTime: Infinity,
  })
}

export function useAct(runId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({
      action,
      feedback,
      answers,
      decisions,
      figureNotes,
      reopen,
      tokens,
      size,
    }: {
      action: GateAction
      feedback?: string
      size?: Size
      answers?: { id: string; text: string }[]
      decisions?: DecisionAnswer[]
      /** Words on figures, sent with the round's answers. */
      figureNotes?: FigureNote[]
      /** The ids of the decisions to ask again. */
      reopen?: string[]
      tokens?: number
    }) =>
      api.act(
        runId,
        action,
        reopen
          ? { decisions: reopen }
          : decisions
            ? figureNotes && figureNotes.length > 0
              ? { answers: decisions, figure_notes: figureNotes }
              : { answers: decisions }
            : answers
              ? { answers }
              : tokens !== undefined
                ? { tokens }
                : feedback === undefined
                  ? size === undefined
                    ? undefined
                    : { size }
                  : size === undefined
                    ? { feedback }
                    : { feedback, size },
      ),
    onSuccess: ({ state }, { action }) => {
      // The list is read from an index that trails the run, so show the new state until the next poll agrees.
      client.setQueryData<RunSummary[]>(['runs'], (runs) =>
        runs?.map((r) => (r.run_id === runId ? { ...r, state } : r)),
      )
      // Leave the waiting state at once, so a second click cannot send a conflicting action.
      client.setQueryData<RunView>(['run', runId], (view) => {
        if (!view) return view
        // A pause is taken at the next step boundary, so the run keeps working and only says it is pausing.
        if (action === 'pause') return { ...view, pause_requested: true }
        return {
          ...view,
          state,
          gate: null,
          ...(action === 'resume' ? { pause: null } : {}),
          ...(action === 'restart' ? { error: null } : {}),
        }
      })
    },
    onSettled: () =>
      Promise.all([
        client.invalidateQueries({ queryKey: ['run', runId] }),
        client.invalidateQueries({ queryKey: ['runs'] }),
      ]),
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

/** The run-start cap and the shared inference limit. Read on every page, because the banners and the Start page need it. */
export function useRate() {
  return useQuery({
    queryKey: ['rate'],
    queryFn: api.rate,
    retry: retryNetworkErrors,
    refetchInterval: 10_000,
  })
}

/** What the Dev drawer shows. It is only read while the drawer is open. */
export function useDevConfig(enabled: boolean) {
  return useQuery({
    queryKey: ['dev-config'],
    queryFn: api.devConfig,
    enabled,
    retry: retryNetworkErrors,
    refetchInterval: 3000,
  })
}

/** The Dev drawer's writes. Each one refreshes what the drawer and the banners show. */
export function useDevActions() {
  const client = useQueryClient()
  const refresh = () =>
    Promise.all([
      client.invalidateQueries({ queryKey: ['dev-config'] }),
      client.invalidateQueries({ queryKey: ['rate'] }),
    ])
  return {
    inject: useMutation({
      mutationFn: (rule: {
        target: FailureTarget
        mode: FailureMode
        count?: number
        until_cleared?: boolean
      }) => api.injectFailure(rule),
      onSettled: refresh,
    }),
    clear: useMutation({ mutationFn: api.clearFailures, onSettled: refresh }),
    latency: useMutation({
      mutationFn: ({ target, ms }: { target: FailureTarget; ms: number }) =>
        api.setLatency(target, ms),
      onSettled: refresh,
    }),
    resetLatency: useMutation({
      mutationFn: api.resetLatency,
      onSettled: refresh,
    }),
    tokenWindow: useMutation({
      mutationFn: (tpm: number) => api.setTokenWindow(tpm),
      onSettled: refresh,
    }),
    reset: useMutation({
      mutationFn: (force: boolean) => api.resetData(force),
      onSettled: refresh,
    }),
  }
}

/** One metrics group over a window, re-read every 30 seconds because the flow numbers move as runs do. */
export function useMetrics<G extends 'summary' | 'flow' | 'cost' | 'resources'>(
  group: G,
  window: MetricsWindow,
) {
  return useQuery({
    queryKey: ['metrics', group, window],
    queryFn: () => api.metrics(group, window),
    refetchInterval: 30_000,
    retry: retryNetworkErrors,
  })
}
