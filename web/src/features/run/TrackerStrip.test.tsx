import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { api, ApiError } from '@/lib/api'
import type { RunSync } from '@/lib/types'
import { awaitingMr, runView } from '@/test/fixtures'
import { inSync, restoreDefaults } from '@/test/mockApi'
import { renderAt } from '@/test/render'

vi.mock('@/lib/api', async (importActual) => {
  const actual = await importActual<typeof import('@/lib/api')>()
  const { apiMock } = await import('@/test/mockApi')
  return { ...actual, api: apiMock() }
})

const outOfSync: RunSync = {
  in_sync: false,
  reason:
    'The ticket is labelled done, but this run is awaiting mr review, which expects in-review.',
  tracker: {
    status: 'done',
    expected: 'in-review',
    in_sync: false,
    url: 'https://github.com/acme/sandbox/issues/2',
  },
  mr: {
    state: 'closed',
    expected: 'open',
    in_sync: false,
    url: 'https://github.com/acme/sandbox/pull/17',
    head_sha: 'abc123',
  },
  checked_at: '2026-10-10T12:00:00Z',
}

beforeEach(() => {
  vi.resetAllMocks()
  restoreDefaults(api as never)
  vi.mocked(api.run).mockResolvedValue(awaitingMr())
})

describe('Tracker and MR strip', () => {
  it('shows the ticket status and the pull request, both in sync', async () => {
    renderAt('/runs/run-2-aaaaaaaa')

    // The first render of the file loads the whole page, which takes longer than the default second on a busy machine.
    const ticket = await screen.findByRole('link', { name: 'done' }, { timeout: 5000 })
    expect(ticket).toHaveAttribute('href', 'https://github.com/acme/sandbox/issues/2')
    expect(screen.getByRole('link', { name: 'open' })).toHaveAttribute(
      'href',
      'https://github.com/acme/sandbox/pull/17',
    )
    expect(screen.getAllByText('in sync')).toHaveLength(2)
    expect(screen.queryByRole('button', { name: /reapply status/i })).not.toBeInTheDocument()
  })

  it('shows what is out of sync with the reason, and offers Reapply status', async () => {
    const user = userEvent.setup()
    vi.mocked(api.runSync).mockResolvedValue(outOfSync)
    vi.mocked(api.reapplyStatus).mockResolvedValue({
      ...inSync,
      tracker: { ...inSync.tracker, status: 'in-review', expected: 'in-review' },
    })
    renderAt('/runs/run-2-aaaaaaaa')

    expect(await screen.findByText(/which expects in-review/)).toBeInTheDocument()
    expect(screen.getAllByText('out of sync')).toHaveLength(2)
    expect(screen.getByText(/expected in-review/)).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /reapply status/i }))

    await waitFor(() => expect(api.reapplyStatus).toHaveBeenCalledWith('run-2-aaaaaaaa'))
    expect(await screen.findByRole('link', { name: 'in-review' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /reapply status/i })).not.toBeInTheDocument()
  })

  it('checks again on Check now', async () => {
    const user = userEvent.setup()
    renderAt('/runs/run-2-aaaaaaaa')
    await screen.findByRole('link', { name: 'done' })
    expect(api.runSync).toHaveBeenCalledTimes(1)

    await user.click(screen.getByRole('button', { name: /check now/i }))

    await waitFor(() => expect(api.runSync).toHaveBeenCalledTimes(2))
  })

  it('says there is no merge request yet before one is opened', async () => {
    vi.mocked(api.run).mockResolvedValue(
      runView({ state: 'RUNNING', mr: null, result: null, current_step: 'implement' }),
    )
    vi.mocked(api.runSync).mockResolvedValue({
      ...inSync,
      tracker: { ...inSync.tracker, status: 'running', expected: 'running' },
      mr: null,
    })
    renderAt('/runs/run-2-aaaaaaaa')

    expect(await screen.findByText('No merge request yet.')).toBeInTheDocument()
  })

  it('lists the warnings the run recorded, such as a failed label update', async () => {
    vi.mocked(api.run).mockResolvedValue(
      awaitingMr({
        warnings: [
          {
            kind: 'tracker_sync',
            message: 'could not set the ticket to in-review: GitHub rejected the token',
          },
        ],
      }),
    )
    renderAt('/runs/run-2-aaaaaaaa')

    expect(await screen.findByRole('list', { name: 'Warnings' })).toHaveTextContent(
      'GitHub rejected the token',
    )
  })

  it('says so when the tracker cannot be checked, and keeps the rest of the page', async () => {
    vi.mocked(api.runSync).mockRejectedValue(
      new ApiError(502, { error: 'tracker_unavailable', message: 'the tracker did not answer' }),
    )
    renderAt('/runs/run-2-aaaaaaaa')

    expect(await screen.findByRole('status')).toHaveTextContent('the tracker did not answer')
    expect(screen.getByText(/Waiting for your approval of the merge request/)).toBeInTheDocument()
  })

  it('shows a read-only tracker as read-only and lists the writes it skipped, never as out of sync', async () => {
    vi.mocked(api.run).mockResolvedValue(
      awaitingMr({
        ticket: {
          id: 'STX-12',
          key: 'STX-12',
          title: 'Add a retry to the sync job',
          url: 'https://example.atlassian.net/browse/STX-12',
          status: null,
          labels: ['aiatm-sandbox'],
          read_only: true,
        },
        skipped: [
          {
            kind: 'tracker_status',
            message: 'status in-review not written',
            wanted: 'In Review',
          },
        ],
      }),
    )
    vi.mocked(api.runSync).mockResolvedValue({
      ...inSync,
      tracker: {
        status: null,
        expected: 'in-review',
        in_sync: true,
        url: 'https://example.atlassian.net/browse/STX-12',
        read_only: true,
      },
    })
    renderAt('/runs/run-2-aaaaaaaa')

    expect(await screen.findByText(/The tracker is read-only/)).toBeInTheDocument()
    expect(await screen.findByRole('link', { name: 'STX-12' })).toHaveAttribute(
      'href',
      'https://example.atlassian.net/browse/STX-12',
    )
    expect(await screen.findByText('read-only')).toBeInTheDocument()
    expect(screen.getByRole('list', { name: 'Skipped tracker writes' })).toHaveTextContent(
      'status in-review not written',
    )
    expect(screen.getByLabelText('Next in the tracker')).toHaveTextContent(
      'Next in the tracker: move STX-12 to In Review.',
    )
    expect(screen.queryByText(/expected/)).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /reapply status/i })).not.toBeInTheDocument()
    expect(screen.getAllByText('in sync')).toHaveLength(1)
  })

  it('does not mention read-only for a tracker the agent writes to', async () => {
    renderAt('/runs/run-2-aaaaaaaa')

    await screen.findByRole('link', { name: 'done' })
    expect(screen.queryByText(/read-only/)).not.toBeInTheDocument()
    expect(screen.queryByRole('list', { name: 'Skipped tracker writes' })).not.toBeInTheDocument()
  })
})
