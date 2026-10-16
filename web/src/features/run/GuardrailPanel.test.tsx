import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { api, ApiError } from '@/lib/api'
import { runView, stepRow } from '@/test/fixtures'
import { restoreDefaults } from '@/test/mockApi'
import { renderAt } from '@/test/render'

vi.mock('@/lib/api', async (importActual) => {
  const actual = await importActual<typeof import('@/lib/api')>()
  const { apiMock } = await import('@/test/mockApi')
  return { ...actual, api: apiMock() }
})

beforeEach(() => {
  vi.resetAllMocks()
  restoreDefaults(api as never)
})

const budgetGate = {
  kind: 'budget',
  phase: 'implement',
  spent: 90_000,
  allowance: 90_000,
  default_extend_tokens: 90_000,
} as const

describe('guardrails on the run page', () => {
  it('offers Extend at the budget gate with the default amount, and sends it', async () => {
    const user = userEvent.setup()
    vi.mocked(api.run).mockResolvedValue(
      runView({ state: 'BUDGET_EXCEEDED', gate: budgetGate, result: null, mr: null }),
    )
    vi.mocked(api.act).mockResolvedValue({ state: 'RUNNING' })
    renderAt('/runs/run-2-aaaaaaaa')

    expect(await screen.findByText(/What it finished is kept/)).toBeInTheDocument()
    const amount = screen.getByRole('spinbutton', { name: 'Tokens to add' })
    expect(amount).toHaveValue(90_000)
    await user.clear(amount)
    await user.type(amount, '20000')
    await user.click(screen.getByRole('button', { name: 'Extend' }))

    await waitFor(() =>
      expect(api.act).toHaveBeenCalledWith('run-2-aaaaaaaa', 'extend_budget', { tokens: 20_000 }),
    )
    expect(screen.getByRole('button', { name: /cancel run/i })).toBeInTheDocument()
  })

  it('shows a retrying call with the attempt, the error and the next try', async () => {
    vi.mocked(api.run).mockResolvedValue(
      runView({
        state: 'RUNNING',
        result: null,
        steps: [stepRow({ step: 'fetch_ticket', status: 'retrying', attempts: 2 })],
        current_step: 'fetch_ticket',
        retry: {
          step: 'fetch_ticket',
          attempt: 2,
          max_attempts: 5,
          last_error: 'tracker answered 503',
          next_retry_at: new Date(Date.now() + 30_000).toISOString(),
        },
      }),
    )
    renderAt('/runs/run-2-aaaaaaaa')

    const note = await screen.findByRole('status')
    expect(note).toHaveTextContent('Retrying fetch ticket: attempt 2 of 5')
    expect(note).toHaveTextContent('tracker answered 503')
    expect(note).toHaveTextContent(/Next try in \d+s/)
  })

  it('asks for a pause and then shows it as pending', async () => {
    const user = userEvent.setup()
    vi.mocked(api.run).mockResolvedValueOnce(runView({ state: 'RUNNING', result: null }))
    vi.mocked(api.run).mockResolvedValue(
      runView({ state: 'RUNNING', result: null, pause_requested: true }),
    )
    vi.mocked(api.act).mockResolvedValue({ state: 'RUNNING' })
    renderAt('/runs/run-2-aaaaaaaa')

    await user.click(await screen.findByRole('button', { name: 'Pause' }))

    await waitFor(() => expect(api.act).toHaveBeenCalledWith('run-2-aaaaaaaa', 'pause', undefined))
    expect(await screen.findByRole('button', { name: 'Pausing...' })).toBeDisabled()
  })

  it('resumes a run paused by the user', async () => {
    const user = userEvent.setup()
    vi.mocked(api.run).mockResolvedValue(
      runView({ state: 'PAUSED', result: null, pause: { reason: 'user' } }),
    )
    vi.mocked(api.act).mockResolvedValue({ state: 'RUNNING' })
    renderAt('/runs/run-2-aaaaaaaa')

    await user.click(await screen.findByRole('button', { name: 'Resume' }))

    await waitFor(() => expect(api.act).toHaveBeenCalledWith('run-2-aaaaaaaa', 'resume', undefined))
  })

  it('locks Resume while the shared inference limit holds the run', async () => {
    const until = new Date(Date.now() + 90_000).toISOString()
    vi.mocked(api.run).mockResolvedValue(
      runView({
        state: 'PAUSED',
        result: null,
        pause: { reason: 'rate_limit', resume_after: until },
      }),
    )
    renderAt('/runs/run-2-aaaaaaaa')

    expect(await screen.findByText(/shared inference limit was reached/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Resume' })).toBeDisabled()
  })

  it('explains a refused resume', async () => {
    const user = userEvent.setup()
    vi.mocked(api.run).mockResolvedValue(
      runView({ state: 'PAUSED', result: null, pause: { reason: 'user' } }),
    )
    vi.mocked(api.act).mockRejectedValue(
      new ApiError(409, { error: 'rate_limited', resume_after: '2026-10-10T12:05:00Z' }),
    )
    renderAt('/runs/run-2-aaaaaaaa')

    await user.click(await screen.findByRole('button', { name: 'Resume' }))

    expect(await screen.findByRole('alert')).toBeInTheDocument()
  })

  it('shows an offline worker as safe, with no actions', async () => {
    vi.mocked(api.run).mockResolvedValue(
      runView({ state: 'UNKNOWN' as never, degraded: true, result: null, gate: null }),
    )
    renderAt('/runs/run-2-aaaaaaaa')

    expect(
      await screen.findByText(/cannot be read while the worker is offline/),
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Pause' })).not.toBeInTheDocument()
    expect(screen.queryByRole('progressbar', { name: 'Tokens' })).not.toBeInTheDocument()
    expect(screen.queryByText('Steps')).not.toBeInTheDocument()
  })
})
