import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { api, ApiError } from '@/lib/api'
import { awaitingAnswer, awaitingPlan } from '@/test/fixtures'
import { ActionPanel } from './ActionPanel'

vi.mock('@/lib/api', async (importActual) => {
  const actual = await importActual<typeof import('@/lib/api')>()
  const { apiMock } = await import('@/test/mockApi')
  return { ...actual, api: apiMock() }
})

beforeEach(() => {
  vi.mocked(api.act).mockReset()
  vi.mocked(api.act).mockResolvedValue({ state: 'RUNNING' })
})

function renderPanel(view = awaitingAnswer()) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return render(
    <QueryClientProvider client={client}>
      <ActionPanel view={view} />
    </QueryClientProvider>,
  )
}

const FIRST = /1\. Which part of checkout fails/
const SECOND = /2\. May the failed step be retried/

describe('the prompt box', () => {
  it('shows one text area per question, the first focused, and Send disabled until all are answered', () => {
    renderPanel()

    expect(screen.getByText('The agent has questions')).toBeInTheDocument()
    expect(screen.getByText('Asked while planning · round 1')).toBeInTheDocument()
    expect(screen.getAllByRole('textbox')).toHaveLength(2)
    expect(screen.getByRole('textbox', { name: FIRST })).toHaveFocus()
    expect(screen.getByRole('button', { name: 'Send answers' })).toBeDisabled()
  })

  it('says implementing when the harness asked', () => {
    renderPanel(
      awaitingAnswer({
        gate: {
          kind: 'questions',
          asked_by: 'implement',
          round: 2,
          questions: [{ id: 'q1', text: 'Which limit?' }],
        },
      }),
    )

    expect(screen.getByText('Asked while implementing · round 2')).toBeInTheDocument()
  })

  it('stays disabled while an answer is only spaces', async () => {
    const user = userEvent.setup()
    renderPanel()

    await user.type(screen.getByRole('textbox', { name: FIRST }), 'the payment')
    await user.type(screen.getByRole('textbox', { name: SECOND }), '   ')

    expect(screen.getByRole('button', { name: 'Send answers' })).toBeDisabled()
  })

  it('sends every answer with its question id, trimmed', async () => {
    const user = userEvent.setup()
    renderPanel()

    await user.type(screen.getByRole('textbox', { name: FIRST }), '  the payment ')
    await user.type(screen.getByRole('textbox', { name: SECOND }), 'yes')
    await user.click(screen.getByRole('button', { name: 'Send answers' }))

    expect(api.act).toHaveBeenCalledWith('run-2-aaaaaaaa', 'answer', {
      answers: [
        { id: 'q1', text: 'the payment' },
        { id: 'q2', text: 'yes' },
      ],
    })
  })

  it('fills one answer from its Use your best judgement chip, and a typed one is replaced', async () => {
    const user = userEvent.setup()
    renderPanel()
    await user.type(screen.getByRole('textbox', { name: SECOND }), 'maybe')

    const chips = screen.getAllByRole('button', { name: /Use your best judgement/ })
    expect(chips).toHaveLength(2)
    await user.click(chips[1])

    expect(screen.getByRole('textbox', { name: SECOND })).toHaveValue('Use your best judgement.')
    expect(screen.getByRole('textbox', { name: FIRST })).toHaveValue('')
    expect(screen.getByRole('button', { name: 'Send answers' })).toBeDisabled()
  })

  it('answers every question with two clicks of the chips and one of Send', async () => {
    const user = userEvent.setup()
    renderPanel()

    for (const chip of screen.getAllByRole('button', { name: /Use your best judgement/ }))
      await user.click(chip)
    await user.click(screen.getByRole('button', { name: 'Send answers' }))

    expect(api.act).toHaveBeenCalledWith('run-2-aaaaaaaa', 'answer', {
      answers: [
        { id: 'q1', text: 'Use your best judgement.' },
        { id: 'q2', text: 'Use your best judgement.' },
      ],
    })
  })

  it('disables Send while sending, so a second click cannot send twice', async () => {
    const user = userEvent.setup()
    vi.mocked(api.act).mockReturnValue(new Promise(() => {}))
    renderPanel()
    for (const chip of screen.getAllByRole('button', { name: /Use your best judgement/ }))
      await user.click(chip)

    await user.click(screen.getByRole('button', { name: 'Send answers' }))

    expect(screen.getByRole('button', { name: 'Sending...' })).toBeDisabled()
    expect(api.act).toHaveBeenCalledTimes(1)
  })

  it('keeps the typed answers and says the action no longer applies on a 409', async () => {
    const user = userEvent.setup()
    vi.mocked(api.act).mockRejectedValue(
      new ApiError(409, { error: 'invalid_state', state: 'AWAITING_PLAN_APPROVAL' }),
    )
    renderPanel()
    await user.type(screen.getByRole('textbox', { name: FIRST }), 'the payment')
    await user.type(screen.getByRole('textbox', { name: SECOND }), 'yes')

    await user.click(screen.getByRole('button', { name: 'Send answers' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'That action no longer applies (the run is awaiting plan approval)',
    )
    expect(screen.getByRole('textbox', { name: FIRST })).toHaveValue('the payment')
  })

  it('shows the plan gate instead once the state changes', () => {
    renderPanel(awaitingPlan())

    expect(screen.queryByText('The agent has questions')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Approve' })).toBeInTheDocument()
  })
})
