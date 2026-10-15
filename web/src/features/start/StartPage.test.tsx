import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { api, ApiError } from '@/lib/api'
import type { Ticket } from '@/lib/types'
import { runView } from '@/test/fixtures'
import { renderAt } from '@/test/render'

vi.mock('@/lib/api', async (importActual) => {
  const actual = await importActual<typeof import('@/lib/api')>()
  return { ...actual, api: { tickets: vi.fn(), startRun: vi.fn(), runs: vi.fn(), run: vi.fn() } }
})

const tickets: Ticket[] = [
  { key: 'HOOK-102', summary: 'Sign webhook payloads', type: 'Story', priority: 'Medium', labels: [], project: 'HOOK' },
  { key: 'BILL-203', summary: 'Add a currency field', type: 'Task', priority: 'Low', labels: [], project: 'BILL' },
]

beforeEach(() => {
  vi.resetAllMocks()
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

    await user.click(screen.getByRole('radio', { name: /50k/ }))
    expect(start).toBeEnabled()
  })

  it('shows the plan and implement split of the chosen preset', async () => {
    const user = userEvent.setup()
    renderAt('/')

    await user.click(await screen.findByRole('radio', { name: /25k/ }))

    expect(screen.getByText(/Plan 5,000/)).toBeInTheDocument()
    expect(screen.getByText(/Implement 20,000/)).toBeInTheDocument()
  })

  it('starts the run and opens its page', async () => {
    const user = userEvent.setup()
    vi.mocked(api.startRun).mockResolvedValue({ run_id: 'run-HOOK-102-aaaaaaaa' })
    vi.mocked(api.run).mockResolvedValue(runView())
    renderAt('/')

    await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))
    await user.click(screen.getByRole('radio', { name: /50k/ }))
    await user.click(screen.getByRole('button', { name: /start run/i }))

    await waitFor(() => expect(api.startRun).toHaveBeenCalledWith('HOOK-102', '50k'))
    expect(await screen.findByText('run-HOOK-102-aaaaaaaa')).toBeInTheDocument()
  })

  it('locks the selection while the start request is in flight, then opens the run', async () => {
    const user = userEvent.setup()
    let resolveStart: (value: { run_id: string }) => void = () => {}
    vi.mocked(api.startRun).mockReturnValue(new Promise((resolve) => (resolveStart = resolve)))
    vi.mocked(api.run).mockResolvedValue(runView())
    renderAt('/')

    await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))
    await user.click(screen.getByRole('radio', { name: /50k/ }))
    await user.click(screen.getByRole('button', { name: /start run/i }))

    expect(screen.getByRole('button', { name: /starting/i })).toBeDisabled()
    expect(screen.getByRole('radio', { name: /BILL-203/ })).toBeDisabled()
    expect(screen.getByRole('radio', { name: /25k/ })).toBeDisabled()

    resolveStart({ run_id: 'run-HOOK-102-aaaaaaaa' })
    expect(await screen.findByText('run-HOOK-102-aaaaaaaa')).toBeInTheDocument()
  })

  it('keeps the selection and shows the error when starting fails', async () => {
    const user = userEvent.setup()
    vi.mocked(api.startRun).mockRejectedValue(new ApiError(503, { error: 'worker_unavailable' }))
    renderAt('/')

    await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))
    await user.click(screen.getByRole('radio', { name: /50k/ }))
    await user.click(screen.getByRole('button', { name: /start run/i }))

    expect(await screen.findByRole('alert')).toHaveTextContent('worker_unavailable')
    expect(screen.getByRole('radio', { name: /HOOK-102/ })).toBeChecked()
    expect(screen.getByRole('radio', { name: /50k/ })).toBeChecked()
  })

  it('clears a stale start error when the selection changes', async () => {
    const user = userEvent.setup()
    vi.mocked(api.startRun).mockRejectedValue(new ApiError(503, { error: 'worker_unavailable' }))
    renderAt('/')

    await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))
    await user.click(screen.getByRole('radio', { name: /50k/ }))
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

    expect(await screen.findByRole('alert')).toHaveTextContent('upstream_unreachable')
  })
})
