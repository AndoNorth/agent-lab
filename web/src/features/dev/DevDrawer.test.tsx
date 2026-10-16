import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { api, ApiError } from '@/lib/api'
import { idleRate, mockDevConfig, restoreDefaults } from '@/test/mockApi'
import { renderAt } from '@/test/render'

vi.mock('@/lib/api', async (importActual) => {
  const actual = await importActual<typeof import('@/lib/api')>()
  const { apiMock } = await import('@/test/mockApi')
  return { ...actual, api: apiMock() }
})

beforeEach(() => {
  vi.resetAllMocks()
  restoreDefaults(api as never)
  vi.mocked(api.tickets).mockResolvedValue([])
})

async function openDrawer() {
  const user = userEvent.setup()
  renderAt('/')
  await user.click(await screen.findByRole('button', { name: 'Dev' }))
  return { user, drawer: await screen.findByRole('dialog', { name: 'Dev drawer' }) }
}

describe('Dev drawer', () => {
  it('injects a failure for the next N calls', async () => {
    const { user } = await openDrawer()
    await user.selectOptions(await screen.findByLabelText('Failure target'), 'tracker')
    await user.selectOptions(screen.getByLabelText('Failure mode'), '503')
    await user.click(screen.getByRole('button', { name: 'Inject' }))

    expect(api.injectFailure).toHaveBeenCalledWith({ target: 'tracker', mode: '503', count: 3 })
  })

  it('injects a failure until cleared, lists it, and clears all', async () => {
    vi.mocked(api.devConfig).mockResolvedValue({
      ...mockDevConfig,
      failures: [{ target: 'llm', mode: '429', count: null, until_cleared: true }],
    })
    const { user } = await openDrawer()
    await user.click(await screen.findByLabelText('until cleared'))
    await user.click(screen.getByRole('button', { name: 'Inject' }))
    expect(api.injectFailure).toHaveBeenCalledWith({
      target: 'llm',
      mode: '503',
      until_cleared: true,
    })

    expect(await screen.findByText('llm 429: until cleared')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Clear all' }))
    expect(api.clearFailures).toHaveBeenCalled()
  })

  it('sets the token window', async () => {
    const { user } = await openDrawer()
    await user.type(await screen.findByLabelText('Tokens per minute'), '500')
    await user.click(screen.getByRole('button', { name: 'Set' }))

    expect(api.setTokenWindow).toHaveBeenCalledWith(500)
  })

  it('asks before resetting data, and offers Reset anyway when runs are going', async () => {
    vi.mocked(api.resetData).mockRejectedValueOnce(
      new ApiError(409, { error: 'runs_active', active: 2 }),
    )
    const { user } = await openDrawer()
    await user.click(await screen.findByRole('button', { name: 'Reset data' }))
    expect(api.resetData).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: 'Confirm reset' }))
    expect(api.resetData).toHaveBeenLastCalledWith(false)

    expect(await screen.findByText(/2 runs are still going/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Reset anyway' }))
    expect(api.resetData).toHaveBeenLastCalledWith(true)
  })

  it('shows only the inference limit on the live profile', async () => {
    vi.mocked(api.devConfig).mockResolvedValue({
      profile: 'live',
      tpm_limit: 600000,
      max_concurrent: 1,
      window_tokens: 0,
      blocked_until: null,
      links: { temporal_ui: null, n8n: null },
    })
    await openDrawer()

    expect(await screen.findByLabelText('Tokens per minute')).toBeInTheDocument()
    expect(screen.queryByLabelText('Failure target')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Reset data' })).not.toBeInTheDocument()
  })
})

describe('banners', () => {
  it('says when the inference limit is holding runs', async () => {
    vi.mocked(api.rate).mockResolvedValue({
      ...idleRate,
      llm_blocked_until: '2026-10-10T12:05:00Z',
    })
    renderAt('/')

    expect(
      await screen.findByText(/Inference limit reached, runs pause at their next model call until/),
    ).toBeInTheDocument()
  })

  it('says when the worker is offline', async () => {
    vi.mocked(api.rate).mockResolvedValue({ ...idleRate, degraded: true })
    renderAt('/')

    expect(await screen.findByText(/Worker offline, runs are safe/)).toBeInTheDocument()
  })
})
