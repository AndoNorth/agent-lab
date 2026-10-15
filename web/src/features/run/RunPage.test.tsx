import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { api, ApiError } from '@/lib/api'
import { isTerminal, retryNetworkErrors } from '@/lib/queries'
import { runView, stepRow } from '@/test/fixtures'
import { renderAt } from '@/test/render'

vi.mock('@/lib/api', async (importActual) => {
  const actual = await importActual<typeof import('@/lib/api')>()
  return { ...actual, api: { tickets: vi.fn(), startRun: vi.fn(), runs: vi.fn(), run: vi.fn() } }
})

beforeEach(() => { vi.mocked(api.run).mockReset() })

describe('RunPage', () => {
  it('renders a completed run', async () => {
    vi.mocked(api.run).mockResolvedValue(runView())
    renderAt('/runs/run-HOOK-102-aaaaaaaa')

    expect(await screen.findByText('HOOK-102')).toBeInTheDocument()
    expect(screen.getByText('Sign webhook payloads with HMAC-SHA256')).toBeInTheDocument()
    expect(screen.getByText('run-HOOK-102-aaaaaaaa')).toBeInTheDocument()
    expect(screen.getByText('Completed')).toBeInTheDocument()
    expect(within(screen.getByRole('list', { name: 'Steps' })).getAllByRole('listitem')).toHaveLength(5)
    expect(screen.getByRole('link', { name: /merge request/i })).toHaveAttribute('href', 'http://gitlab.mock/acme/app/-/merge_requests/1')
    expect(screen.getByRole('progressbar', { name: 'Tokens' })).toHaveAttribute('aria-valuenow', '5500')
  })

  it('renders a run without a ticket yet', async () => {
    vi.mocked(api.run).mockResolvedValue(
      runView({ state: 'RUNNING', ticket: null, result: null, steps: [stepRow({ status: 'running', duration_ms: null })], current_step: 'fetch_ticket' }),
    )
    renderAt('/runs/run-HOOK-102-aaaaaaaa')

    expect(await screen.findByText('Running')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /merge request/i })).not.toBeInTheDocument()
  })

  it('shows the failing step and message', async () => {
    vi.mocked(api.run).mockResolvedValue(
      runView({
        state: 'FAILED',
        result: null,
        steps: [stepRow({ status: 'failed', last_error: 'Issue does not exist' })],
        error: { step: 'fetch_ticket', message: 'Issue does not exist' },
      }),
    )
    renderAt('/runs/run-HOOK-102-aaaaaaaa')

    expect(await screen.findByText('Failed')).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('fetch_ticket')
    expect(screen.getByRole('alert')).toHaveTextContent('Issue does not exist')
  })

  it('says when the run does not exist', async () => {
    vi.mocked(api.run).mockRejectedValue(new ApiError(404, { error: 'not_found' }))
    renderAt('/runs/run-NOPE-1-aaaaaaaa')

    expect(await screen.findByRole('alert')).toHaveTextContent('not found')
  })

  it('says when the worker is offline', async () => {
    vi.mocked(api.run).mockRejectedValue(new ApiError(503, { error: 'worker_unavailable' }))
    renderAt('/runs/run-HOOK-102-aaaaaaaa')

    expect(await screen.findByRole('alert')).toHaveTextContent('worker_unavailable')
  })

  it('keeps the last known state and shows a note when a refresh fails', async () => {
    const user = userEvent.setup()
    vi.mocked(api.run).mockResolvedValue(runView())
    renderAt('/runs/run-HOOK-102-aaaaaaaa')
    await screen.findByText('Completed')

    vi.mocked(api.run).mockRejectedValue(new ApiError(503, { error: 'worker_unavailable' }))
    await user.click(screen.getByRole('button', { name: /refresh/i }))

    expect(await screen.findByRole('status')).toHaveTextContent('Could not refresh')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.getByText('Completed')).toBeInTheDocument()
    expect(screen.getByRole('progressbar', { name: 'Tokens' })).toBeInTheDocument()
  })

  it('only links the merge request when it is an http(s) url', async () => {
    vi.mocked(api.run).mockResolvedValue(runView({ result: { mr_url: 'javascript:alert(1)', comment_id: 'stub-1' } }))
    renderAt('/runs/run-HOOK-102-aaaaaaaa')
    await screen.findByText('Completed')

    expect(screen.queryByRole('link', { name: /merge request/i })).not.toBeInTheDocument()
  })

  it('refreshes on demand', async () => {
    const user = userEvent.setup()
    vi.mocked(api.run).mockResolvedValue(runView())
    renderAt('/runs/run-HOOK-102-aaaaaaaa')
    await screen.findByText('Completed')
    const calls = vi.mocked(api.run).mock.calls.length

    await user.click(screen.getByRole('button', { name: /refresh/i }))

    await vi.waitFor(() => expect(vi.mocked(api.run).mock.calls.length).toBeGreaterThan(calls))
  })
})

describe('isTerminal', () => {
  it.each([
    ['COMPLETED', true],
    ['FAILED', true],
    ['CANCELLED', true],
    ['RUNNING', false],
    ['AWAITING_PLAN_APPROVAL', false],
    ['PAUSED', false],
    ['UNKNOWN', false],
  ] as const)('%s is %s', (state, expected) => {
    expect(isTerminal(state)).toBe(expected)
  })
})

describe('retryNetworkErrors', () => {
  it('does not retry API errors', () => {
    expect(retryNetworkErrors(0, new ApiError(503, { error: 'worker_unavailable' }))).toBe(false)
  })

  it('retries network failures a couple of times', () => {
    expect(retryNetworkErrors(0, new TypeError('fetch failed'))).toBe(true)
    expect(retryNetworkErrors(2, new TypeError('fetch failed'))).toBe(false)
  })
})
