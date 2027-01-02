import { screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { api } from '@/lib/api'
import type { RunSummary, TicketSummary } from '@/lib/types'
import { restoreDefaults } from '@/test/mockApi'
import { renderAt } from '@/test/render'

vi.mock('@/lib/api', async (importActual) => {
  const actual = await importActual<typeof import('@/lib/api')>()
  const { apiMock } = await import('@/test/mockApi')
  return { ...actual, api: apiMock() }
})

const ticket = (id: string): TicketSummary => ({
  id,
  key: id,
  title: `Title of ${id}`,
  url: null,
  status: 'ready',
  labels: [],
})

const waiting: RunSummary = {
  run_id: 'run-HOOK-102-aaaaaaaa',
  ticket_id: 'HOOK-102',
  ticket_key: 'HOOK-102',
  title: 'Sign payloads',
  state: 'AWAITING_PLAN_APPROVAL',
  current_step: 'approve_plan',
  spent_tokens: 5_500,
  total_tokens: 200_000,
  cost_usd: 0.42,
  started_at: new Date(Date.now() - 3 * 3_600_000).toISOString(),
  updated_at: new Date(Date.now() - 3 * 3_600_000).toISOString(),
  step_started_at: new Date(Date.now() - 12 * 60_000).toISOString(),
}

beforeEach(() => {
  vi.resetAllMocks()
  restoreDefaults(api as never)
  vi.mocked(api.tickets).mockResolvedValue([ticket('HOOK-101'), ticket('HOOK-102')])
  vi.mocked(api.runs).mockResolvedValue([
    waiting,
    {
      ...waiting,
      run_id: 'run-HOOK-103-bbbbbbbb',
      ticket_id: 'HOOK-103',
      ticket_key: 'HOOK-103',
      state: 'RUNNING',
    },
  ])
})

describe('BoardPage', () => {
  it('draws a run waiting at a gate with its step, cost, tokens and the wait since the step began', async () => {
    renderAt('/board')

    const column = await screen.findByRole('region', { name: 'Waiting on you' })
    const card = await within(column).findByRole('link', { name: /HOOK-102/ })
    expect(card).toHaveAttribute('href', '/runs/run-HOOK-102-aaaaaaaa')
    expect(card).toHaveTextContent('At Approve plan')
    expect(card).toHaveTextContent('$0.42')
    expect(card).toHaveTextContent('5,500 of 200,000 tokens')
    expect(card).toHaveTextContent('In column 12 min')
    expect(card.getAttribute('style')).toContain('var(--s-wait)')
    expect(
      within(await screen.findByRole('region', { name: 'Ready' })).getByText('HOOK-101'),
    ).toBeInTheDocument()
  })

  it('shows the count of runs waiting on a person on the Board item in the header', async () => {
    renderAt('/board')

    expect(await screen.findByLabelText('1 waiting on you')).toBeInTheDocument()
  })

  it('draws no column until the run list answers, so no issue shows in Ready by mistake', async () => {
    vi.mocked(api.runs).mockReturnValue(new Promise(() => {}))
    renderAt('/board')

    expect(await screen.findByText('Loading the board...')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Ready' })).not.toBeInTheDocument()
  })
})
