import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { api, ApiError } from '@/lib/api'
import type { RunSummary, TicketSummary } from '@/lib/types'
import { awaitingPlan } from '@/test/fixtures'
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
    expect(card.closest('li')?.getAttribute('style')).toContain('var(--s-wait)')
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

  // Source: issue #213 and docs/system-design/ops-ui.md, "The actions on a card".
  describe('card actions', () => {
    const plan = awaitingPlan({ run_id: 'run-HOOK-102-aaaaaaaa' })

    beforeEach(() => {
      vi.mocked(api.run).mockResolvedValue(plan)
      vi.mocked(api.act).mockResolvedValue({ state: 'AWAITING_MR_REVIEW' })
    })

    it('opens a peek with the plan and a focused Approve, and approves only when Approve is pressed', async () => {
      const user = userEvent.setup()
      renderAt('/board')

      await user.click(await screen.findByRole('button', { name: 'Approve HOOK-102' }))

      const peek = await screen.findByRole('dialog', { name: 'Review the plan of HOOK-102' })
      expect(await within(peek).findByText(/Sign the body with HMAC-SHA256/)).toBeInTheDocument()
      const approve = within(peek).getByRole('button', { name: 'Approve' })
      expect(approve).toHaveFocus()
      expect(api.act).not.toHaveBeenCalled()

      await user.click(approve)

      expect(api.act).toHaveBeenCalledWith('run-HOOK-102-aaaaaaaa', 'approve_plan', undefined)
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    })

    it('shows the 409 message on the card and in the peek when the run has moved on, then refreshes the list', async () => {
      vi.mocked(api.act).mockRejectedValue(
        new ApiError(409, { error: 'wrong_state', state: 'AWAITING_MR_REVIEW' }),
      )
      const user = userEvent.setup()
      renderAt('/board')
      await user.click(await screen.findByRole('button', { name: 'Approve HOOK-102' }))
      const peek = await screen.findByRole('dialog')
      const approve = await within(peek).findByRole('button', { name: 'Approve' })
      const runsBefore = vi.mocked(api.runs).mock.calls.length
      await user.click(approve)

      const message =
        'That action no longer applies (the run is awaiting mr review). The page is refreshing.'
      expect(await within(peek).findByText(message)).toBeInTheDocument()
      expect(screen.getAllByText(message)).toHaveLength(2)
      await vi.waitFor(() =>
        expect(vi.mocked(api.runs).mock.calls.length).toBeGreaterThan(runsBefore),
      )
    })

    it('opens the run page feedback dialog for Reject, and sends the feedback', async () => {
      const user = userEvent.setup()
      renderAt('/board')

      await user.click(await screen.findByRole('button', { name: 'Reject HOOK-102' }))
      const dialog = await screen.findByRole('dialog', { name: 'Reject the plan' })
      await user.type(within(dialog).getByLabelText('Feedback'), 'Wrong scope')
      await user.click(within(dialog).getByRole('button', { name: 'Send and re-plan' }))

      expect(api.act).toHaveBeenCalledWith('run-HOOK-102-aaaaaaaa', 'reject_plan', {
        feedback: 'Wrong scope',
      })
    })

    it('asks once before cancelling a running card', async () => {
      vi.mocked(api.act).mockResolvedValue({ state: 'CANCELLED' })
      const user = userEvent.setup()
      renderAt('/board')

      await user.click(await screen.findByRole('button', { name: 'Cancel HOOK-103' }))
      expect(api.act).not.toHaveBeenCalled()
      await user.click(screen.getByRole('button', { name: 'Yes, cancel it' }))

      expect(api.act).toHaveBeenCalledWith('run-HOOK-103-bbbbbbbb', 'cancel', undefined)
    })

    it('opens a Start panel with no preset chosen, the earlier-run mark and its warning, and a link to the Start page', async () => {
      vi.mocked(api.runs).mockResolvedValue([
        {
          ...waiting,
          run_id: 'run-HOOK-101-old',
          ticket_id: 'HOOK-101',
          ticket_key: 'HOOK-101',
          state: 'COMPLETED',
        },
      ])
      vi.mocked(api.startRun).mockResolvedValue({ run_id: 'run-HOOK-101-new' } as never)
      const user = userEvent.setup()
      renderAt('/board')

      await user.click(await screen.findByRole('button', { name: 'Start HOOK-101' }))

      const panel = await screen.findByRole('dialog', { name: 'Start HOOK-101' })
      for (const radio of within(panel).getAllByRole('radio')) expect(radio).not.toBeChecked()
      const start = within(panel).getByRole('button', { name: 'Start run' })
      expect(start).toBeDisabled()
      expect(within(panel).getByText('run before')).toBeInTheDocument()
      expect(within(panel).getByRole('alert', { name: 'Start warning' })).toHaveTextContent(
        'Already run 1 time.',
      )
      expect(
        within(panel).getByRole('link', { name: 'Other options on the Start page' }),
      ).toHaveAttribute('href', '/')

      await user.click(within(panel).getByRole('radio', { name: '100k tokens' }))
      await user.click(start)

      expect(api.startRun).toHaveBeenCalledWith('HOOK-101', '100k')
    })

    it('links Answer to the run page at the question', async () => {
      vi.mocked(api.runs).mockResolvedValue([{ ...waiting, state: 'AWAITING_ANSWER' }])
      renderAt('/board')

      expect(await screen.findByRole('link', { name: 'Answer HOOK-102' })).toHaveAttribute(
        'href',
        '/runs/run-HOOK-102-aaaaaaaa#action',
      )
    })
  })
})
