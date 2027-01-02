import { screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { api } from '@/lib/api'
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
  // Under 720px wide.
  vi.stubGlobal('matchMedia', () => ({
    matches: true,
    addEventListener: () => {},
    removeEventListener: () => {},
  }))
  vi.mocked(api.tickets).mockResolvedValue([
    { id: '7', key: '#7', title: 'Fix the footer', url: null, status: 'ready', labels: [] },
  ])
  vi.mocked(api.runs).mockResolvedValue([
    {
      run_id: 'run-8-aaaaaaaa',
      ticket_id: '8',
      ticket_key: '#8',
      title: 'Sign payloads',
      state: 'AWAITING_MR_REVIEW',
      current_step: 'review_mr',
      spent_tokens: 1,
      total_tokens: 2,
      cost_usd: 0,
      started_at: null,
      updated_at: null,
      step_started_at: null,
    },
  ])
})

afterEach(() => vi.unstubAllGlobals())

describe('StartPage on a narrow screen', () => {
  it('shows the same states, each row with its key, title, state and action', async () => {
    renderAt('/')

    const open = await screen.findByRole('group', { name: 'Open runs' })
    const row = within(open).getByRole('listitem')
    expect(row).toHaveTextContent('#8')
    expect(row).toHaveTextContent('Sign payloads')
    expect(row).toHaveTextContent('Waiting on you')
    expect(row).toHaveTextContent('MR review')
    expect(within(row).getByRole('link', { name: 'Open run' })).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: /#7/ })).toBeInTheDocument()
    expect(screen.getByText('Ready')).toBeInTheDocument()
  })
})
