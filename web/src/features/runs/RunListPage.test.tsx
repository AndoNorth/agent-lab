import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { api, ApiError } from '@/lib/api'
import type { RunState, RunSummary } from '@/lib/types'
import { planGate, runView } from '@/test/fixtures'
import { restoreDefaults } from '@/test/mockApi'
import { renderAt } from '@/test/render'

vi.mock('@/lib/api', async (importActual) => {
  const actual = await importActual<typeof import('@/lib/api')>()
  const { apiMock } = await import('@/test/mockApi')
  return { ...actual, api: apiMock() }
})

function summary(id: string, state: RunState, overrides: Partial<RunSummary> = {}): RunSummary {
  return {
    run_id: `run-${id}-aaaaaaaa`,
    ticket_id: id,
    ticket_key: `#${id}`,
    title: `Ticket ${id}`,
    state,
    current_step: null,
    spent_tokens: 1200,
    total_tokens: 100_000,
    cost_usd: 0,
    started_at: '2026-10-16T12:00:00Z',
    updated_at: '2026-10-16T12:05:00Z',
    step_started_at: null,
    ...overrides,
  }
}

const RUNS: RunSummary[] = [
  summary('1', 'AWAITING_PLAN_APPROVAL', { current_step: 'approve_plan' }),
  summary('2', 'COMPLETED'),
  summary('3', 'FAILED'),
  summary('4', 'RUNNING', { current_step: 'implement' }),
  summary('5', 'BUDGET_EXCEEDED', { current_step: 'implement', spent_tokens: 90_000 }),
  summary('6', 'CANCELLED'),
]

beforeEach(() => {
  vi.resetAllMocks()
  restoreDefaults(api as never)
  vi.mocked(api.runs).mockResolvedValue(RUNS)
})

describe('RunListPage', () => {
  it('lists every run with its badge, ticket, step and spend', async () => {
    renderAt('/runs')

    const list = await screen.findByRole('list', { name: 'Runs' })
    const rows = within(list).getAllByRole('link')
    expect(rows).toHaveLength(6)
    expect(rows[0]).toHaveAccessibleName(/#1.*Ticket 1.*Waiting for approval.*At Approve plan/)
    expect(rows[0]).toHaveAttribute('href', '/runs/run-1-aaaaaaaa')
    expect(within(rows[4]!).getByText('90,000 of 100,000 tokens')).toBeInTheDocument()
    expect(within(rows[4]!).getByText('Budget exceeded')).toBeInTheDocument()
  })

  it('filters by state group and counts each group', async () => {
    const user = userEvent.setup()
    renderAt('/runs')
    await screen.findByRole('list', { name: 'Runs' })

    // Waiting for an answer, an approval and an extension all need a person.
    expect(screen.getByRole('button', { name: /^needs you 2$/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^all 6$/i })).toHaveAttribute('aria-pressed', 'true')

    await user.click(screen.getByRole('button', { name: /^needs you/i }))
    const rows = within(screen.getByRole('list', { name: 'Runs' })).getAllByRole('link')
    expect(rows.map((row) => row.getAttribute('href'))).toEqual([
      '/runs/run-1-aaaaaaaa',
      '/runs/run-5-aaaaaaaa',
    ])
    expect(screen.getByRole('button', { name: /^needs you/i })).toHaveAttribute(
      'aria-pressed',
      'true',
    )

    await user.click(screen.getByRole('button', { name: /^failed/i }))
    expect(within(screen.getByRole('list', { name: 'Runs' })).getAllByRole('link')).toHaveLength(1)
  })

  it('says so when a filter matches nothing', async () => {
    const user = userEvent.setup()
    renderAt('/runs')
    await screen.findByRole('list', { name: 'Runs' })

    await user.click(screen.getByRole('button', { name: /^paused/i }))

    expect(screen.getByText('No runs in this state.')).toBeInTheDocument()
    expect(screen.queryByRole('list', { name: 'Runs' })).not.toBeInTheDocument()
  })

  it('shows an Offline chip only while a run cannot be read', async () => {
    renderAt('/runs')
    await screen.findByRole('list', { name: 'Runs' })
    expect(screen.queryByRole('button', { name: /^offline/i })).not.toBeInTheDocument()
  })

  it('lists a run the worker cannot read as offline, with no spend', async () => {
    vi.mocked(api.runs).mockResolvedValue([
      summary('7', 'UNKNOWN', {
        title: '',
        spent_tokens: null,
        total_tokens: null,
        cost_usd: null,
      }),
    ])
    renderAt('/runs')

    const row = await screen.findByRole('link', { name: /#7/ })
    // With no ticket read, the run is named by the ticket id and not by a bare number.
    expect(within(row).getByText('Ticket #7')).toBeInTheDocument()
    expect(within(row).getByText('Offline')).toBeInTheDocument()
    expect(within(row).getByText('unknown')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^offline 1$/i })).toBeInTheDocument()
  })

  it('points to the Start page when there are no runs', async () => {
    vi.mocked(api.runs).mockResolvedValue([])
    renderAt('/runs')

    expect(await screen.findByText(/No runs yet\./)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Start one from a ticket' })).toHaveAttribute(
      'href',
      '/',
    )
  })

  it('says why the list could not load', async () => {
    vi.mocked(api.runs).mockRejectedValue(new ApiError(503, { error: 'worker_unavailable' }))
    renderAt('/runs')

    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load the runs')
  })

  it('reopens a run that waits at a gate, with its action', async () => {
    const user = userEvent.setup()
    vi.mocked(api.run).mockResolvedValue(
      runView({
        run_id: 'run-1-aaaaaaaa',
        state: 'AWAITING_PLAN_APPROVAL',
        current_step: 'approve_plan',
        gate: planGate,
      }),
    )
    renderAt('/runs')

    await user.click(await screen.findByRole('link', { name: /#1.*Ticket 1/ }))

    expect(await screen.findByRole('button', { name: 'Approve' })).toBeInTheDocument()
    expect(api.run).toHaveBeenCalledWith('run-1-aaaaaaaa')
  })

  it('is reachable from the header on every page', async () => {
    renderAt('/')

    expect(await screen.findByRole('link', { name: 'Runs' })).toHaveAttribute('href', '/runs')
  })
})
