import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { api, ApiError } from '@/lib/api'
import type { TicketSummary } from '@/lib/types'
import { runView } from '@/test/fixtures'
import { restoreDefaults } from '@/test/mockApi'
import { renderAt } from '@/test/render'

vi.mock('@/lib/api', async (importActual) => {
  const actual = await importActual<typeof import('@/lib/api')>()
  const { apiMock } = await import('@/test/mockApi')
  return { ...actual, api: apiMock() }
})

const tickets: TicketSummary[] = [
  {
    id: 'HOOK-102',
    key: 'HOOK-102',
    title: 'Sign webhook payloads',
    url: null,
    status: 'ready',
    type: 'Story',
    priority: 'Medium',
    labels: [],
    project: 'HOOK',
  },
  {
    id: 'BILL-203',
    key: 'BILL-203',
    title: 'Add a currency field',
    url: null,
    status: 'ready',
    type: 'Task',
    priority: 'Low',
    labels: [],
    project: 'BILL',
  },
]

beforeEach(() => {
  vi.resetAllMocks()
  restoreDefaults(api as never)
  vi.mocked(api.tickets).mockResolvedValue(tickets)
})

describe('StartPage', () => {
  it('groups tickets by project', async () => {
    renderAt('/')

    expect(await screen.findByRole('group', { name: 'HOOK' })).toBeInTheDocument()
    expect(screen.getByRole('group', { name: 'BILL' })).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: /HOOK-102/ })).toBeInTheDocument()
  })

  it('keeps Start disabled until a ticket and a preset are chosen', async () => {
    const user = userEvent.setup()
    renderAt('/')
    const start = await screen.findByRole('button', { name: /start run/i })
    expect(start).toBeDisabled()

    await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))
    expect(start).toBeDisabled()

    await user.click(screen.getByRole('radio', { name: /200k/ }))
    expect(start).toBeEnabled()
  })

  it('shows the plan and implement split of the chosen preset', async () => {
    const user = userEvent.setup()
    renderAt('/')

    await user.click(await screen.findByRole('radio', { name: /100k/ }))

    expect(screen.getByText(/Plan 10,000/)).toBeInTheDocument()
    expect(screen.getByText(/Implement 90,000/)).toBeInTheDocument()
  })

  it('starts the run and opens its page', async () => {
    const user = userEvent.setup()
    vi.mocked(api.startRun).mockResolvedValue({ run_id: 'run-2-aaaaaaaa' })
    vi.mocked(api.run).mockResolvedValue(runView())
    renderAt('/')

    await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))
    await user.click(screen.getByRole('radio', { name: /200k/ }))
    await user.click(screen.getByRole('button', { name: /start run/i }))

    await waitFor(() => expect(api.startRun).toHaveBeenCalledWith('HOOK-102', '200k'))
    expect(await screen.findByText('run-2-aaaaaaaa')).toBeInTheDocument()
  })

  it('locks the selection while the start request is in flight, then opens the run', async () => {
    const user = userEvent.setup()
    let resolveStart: (value: { run_id: string }) => void = () => {}
    vi.mocked(api.startRun).mockReturnValue(new Promise((resolve) => (resolveStart = resolve)))
    vi.mocked(api.run).mockResolvedValue(runView())
    renderAt('/')

    await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))
    await user.click(screen.getByRole('radio', { name: /200k/ }))
    await user.click(screen.getByRole('button', { name: /start run/i }))

    expect(screen.getByRole('button', { name: /starting/i })).toBeDisabled()
    expect(screen.getByRole('radio', { name: /BILL-203/ })).toBeDisabled()
    expect(screen.getByRole('radio', { name: /100k/ })).toBeDisabled()

    resolveStart({ run_id: 'run-2-aaaaaaaa' })
    expect(await screen.findByText('run-2-aaaaaaaa')).toBeInTheDocument()
  })

  it('keeps the selection and shows the error when starting fails', async () => {
    const user = userEvent.setup()
    vi.mocked(api.startRun).mockRejectedValue(new ApiError(503, { error: 'worker_unavailable' }))
    renderAt('/')

    await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))
    await user.click(screen.getByRole('radio', { name: /200k/ }))
    await user.click(screen.getByRole('button', { name: /start run/i }))

    expect(await screen.findByRole('alert')).toHaveTextContent('worker is offline')
    expect(screen.getByRole('radio', { name: /HOOK-102/ })).toBeChecked()
    expect(screen.getByRole('radio', { name: /200k/ })).toBeChecked()
  })

  it('clears a stale start error when the selection changes', async () => {
    const user = userEvent.setup()
    vi.mocked(api.startRun).mockRejectedValue(new ApiError(503, { error: 'worker_unavailable' }))
    renderAt('/')

    await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))
    await user.click(screen.getByRole('radio', { name: /200k/ }))
    await user.click(screen.getByRole('button', { name: /start run/i }))
    await screen.findByRole('alert')

    await user.click(screen.getByRole('radio', { name: /BILL-203/ }))

    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('says when there are no tickets', async () => {
    vi.mocked(api.tickets).mockResolvedValue([])
    renderAt('/')

    expect(await screen.findByText('No tickets available.')).toBeInTheDocument()
  })

  it('explains when the tickets cannot be loaded', async () => {
    vi.mocked(api.tickets).mockRejectedValue(new ApiError(502, { error: 'upstream_unreachable' }))
    renderAt('/')

    expect(await screen.findByRole('alert')).toHaveTextContent('The server answered 502')
  })

  it('shows one unlabelled group for a tracker with no projects', async () => {
    vi.mocked(api.tickets).mockResolvedValue([
      { id: '7', key: '#7', title: 'Fix the footer', url: null, status: 'ready', labels: [] },
    ])
    renderAt('/')

    const group = await screen.findByRole('group', { name: 'Tickets' })
    expect(group).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: /#7/ })).toBeInTheDocument()
    expect(screen.queryByText('undefined')).not.toBeInTheDocument()
  })

  it('links to the running run when the ticket is already busy', async () => {
    const user = userEvent.setup()
    vi.mocked(api.startRun).mockRejectedValue(
      new ApiError(409, { error: 'ticket_busy', run_id: 'run-HOOK-102-bbbbbbbb' }),
    )
    renderAt('/')

    await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))
    await user.click(screen.getByRole('radio', { name: /200k/ }))
    await user.click(screen.getByRole('button', { name: /start run/i }))

    expect(await screen.findByRole('alert')).toHaveTextContent('already has a run in progress')
    expect(screen.getByRole('link', { name: 'Open it' })).toHaveAttribute(
      'href',
      '/runs/run-HOOK-102-bbbbbbbb',
    )
  })

  it('says which cap refused a start and keeps the selection', async () => {
    const user = userEvent.setup()
    vi.mocked(api.startRun).mockRejectedValue(
      new ApiError(429, { error: 'rate_cap', used: 5, cap: 5, retry_after_s: 600 }),
    )
    renderAt('/')

    await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))
    await user.click(screen.getByRole('radio', { name: /200k/ }))
    await user.click(screen.getByRole('button', { name: /start run/i }))

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Run cap reached: 5 of 5 runs started in the last hour. The next slot frees up in 10 min.',
    )
    expect(screen.getByRole('radio', { name: /HOOK-102/ })).toBeChecked()
  })

  it('shows how many runs the hour has used', async () => {
    renderAt('/')

    expect(await screen.findByText('Runs this hour: 1 of 5')).toBeInTheDocument()
  })
})
