import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { api, ApiError } from '@/lib/api'
import { isTerminal, retryNetworkErrors } from '@/lib/queries'
import type { RunMetrics, RunSummary } from '@/lib/types'
import metricsAnswer from '@/test/captured/run-metrics-completed.json'
import { awaitingAnswer, awaitingMr, awaitingPlan, runView, stepRow } from '@/test/fixtures'
import { renderAt } from '@/test/render'

vi.mock('@/lib/api', async (importActual) => {
  const actual = await importActual<typeof import('@/lib/api')>()
  const { apiMock } = await import('@/test/mockApi')
  return { ...actual, api: apiMock() }
})

beforeEach(() => {
  vi.mocked(api.run).mockReset()
  vi.mocked(api.act).mockReset()
  vi.mocked(api.runMetrics)
    .mockReset()
    .mockRejectedValue(new ApiError(404, { error: 'not_found' }))
  vi.mocked(api.runs).mockReset().mockResolvedValue([])
})

const metrics = metricsAnswer as unknown as RunMetrics

describe('RunPage', () => {
  it("shows a live run's sampled peak, read from its run metrics", async () => {
    vi.mocked(api.run).mockResolvedValue(runView())
    vi.mocked(api.runMetrics).mockResolvedValue({
      ...metrics,
      resource_peak: {
        cpu_pct: {
          value: 12.5,
          unit: 'percent',
          better: 'down',
          source: 'sampler',
          partial: false,
        },
        mem_bytes: {
          value: 3 * 1024 ** 2,
          unit: 'bytes',
          better: 'down',
          source: 'sampler',
          partial: false,
        },
        methods: ['workdir'],
      },
    })
    renderAt('/runs/run-2-aaaaaaaa')

    expect(await screen.findByTestId('breakdown-peak')).toHaveTextContent('12.5% CPU, 3.0 MiB')
  })

  it('renders a completed run', async () => {
    vi.mocked(api.run).mockResolvedValue(runView())
    renderAt('/runs/run-2-aaaaaaaa')

    expect(await screen.findByRole('link', { name: '#2' })).toHaveAttribute(
      'href',
      'https://github.com/acme/sandbox/issues/2',
    )
    expect(screen.getByText('Sign webhook payloads with HMAC-SHA256')).toBeInTheDocument()
    expect(screen.getByText('run-2-aaaaaaaa')).toBeInTheDocument()
    expect(screen.getByText('Completed')).toBeInTheDocument()
    expect(
      within(screen.getByRole('list', { name: 'Steps' })).getAllByRole('listitem'),
    ).toHaveLength(5)
    expect(screen.getByRole('link', { name: /merge request/i })).toHaveAttribute(
      'href',
      'https://github.com/acme/sandbox/pull/17',
    )
    expect(screen.getByRole('progressbar', { name: 'Tokens' })).toHaveAttribute(
      'aria-valuenow',
      '5500',
    )
  })

  it("says so only when the run uses the owner's own Claude token", async () => {
    vi.mocked(api.run).mockResolvedValue(runView({ own_claude_token: true }))
    const { unmount } = renderAt('/runs/run-2-aaaaaaaa')
    expect(await screen.findByText('running on your Claude token')).toBeInTheDocument()
    unmount()

    vi.mocked(api.run).mockResolvedValue(runView())
    renderAt('/runs/run-2-aaaaaaaa')
    await screen.findByText('run-2-aaaaaaaa')
    expect(screen.queryByText(/your Claude token/)).not.toBeInTheDocument()
  })

  it('names the run owner, with or without their own token', async () => {
    vi.mocked(api.run).mockResolvedValue(runView({ own_claude_token: true, owner: 'ando' }))
    const { unmount } = renderAt('/runs/run-2-aaaaaaaa')
    expect(await screen.findByText("running on ando's Claude token")).toBeInTheDocument()
    unmount()

    vi.mocked(api.run).mockResolvedValue(runView({ owner: 'ando' }))
    renderAt('/runs/run-2-aaaaaaaa')
    expect(await screen.findByText('for ando')).toBeInTheDocument()
  })

  it('renders a run without a ticket yet', async () => {
    vi.mocked(api.run).mockResolvedValue(
      runView({
        state: 'RUNNING',
        ticket: null,
        result: null,
        steps: [stepRow({ status: 'running', duration_ms: null })],
        current_step: 'fetch_ticket',
      }),
    )
    renderAt('/runs/run-2-aaaaaaaa')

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
    renderAt('/runs/run-2-aaaaaaaa')

    expect(await screen.findByText('Failed')).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('The run failed at Fetch ticket.')
    expect(screen.getByRole('alert')).not.toHaveTextContent('fetch_ticket')
    expect(screen.getByRole('alert')).toHaveTextContent('Issue does not exist')
  })

  it('names a failed run that never read its ticket by the ticket id', async () => {
    vi.mocked(api.run).mockResolvedValue(
      runView({
        run_id: 'run-4-bb24408d',
        state: 'FAILED',
        ticket: null,
        result: null,
        steps: [stepRow({ status: 'failed', last_error: 'upstream error' })],
        error: { step: 'fetch_ticket', message: 'upstream error' },
      }),
    )
    renderAt('/runs/run-4-bb24408d')

    expect(await screen.findByRole('heading', { name: 'Ticket 4' })).toBeInTheDocument()
  })

  it('names an unreadable run by its ticket id', async () => {
    const base = runView()
    vi.mocked(api.run).mockResolvedValue(
      runView({
        state: 'UNKNOWN' as never,
        degraded: true,
        ticket: { ...base.ticket!, key: '2', title: '', url: '' },
      }),
    )
    renderAt('/runs/run-2-aaaaaaaa')

    expect(await screen.findByRole('heading', { name: 'Ticket 2' })).toBeInTheDocument()
  })

  it('says when the run does not exist', async () => {
    vi.mocked(api.run).mockRejectedValue(new ApiError(404, { error: 'not_found' }))
    renderAt('/runs/run-NOPE-aaaaaaaa')

    expect(await screen.findByRole('alert')).toHaveTextContent('not found')
  })

  it('says when the worker is offline', async () => {
    vi.mocked(api.run).mockRejectedValue(new ApiError(503, { error: 'worker_unavailable' }))
    renderAt('/runs/run-2-aaaaaaaa')

    expect(await screen.findByRole('alert')).toHaveTextContent('The worker is offline')
  })

  it('keeps the last known state and shows a note when a refresh fails', async () => {
    const user = userEvent.setup()
    vi.mocked(api.run).mockResolvedValue(runView())
    renderAt('/runs/run-2-aaaaaaaa')
    await screen.findByText('Completed')

    vi.mocked(api.run).mockRejectedValue(new ApiError(503, { error: 'worker_unavailable' }))
    await user.click(screen.getByRole('button', { name: /refresh/i }))

    expect(await screen.findByRole('status')).toHaveTextContent('Could not refresh')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.getByText('Completed')).toBeInTheDocument()
    expect(screen.getByRole('progressbar', { name: 'Tokens' })).toBeInTheDocument()
  })

  it('only links the merge request when it is an http(s) url', async () => {
    vi.mocked(api.run).mockResolvedValue(
      runView({
        result: { mr_url: 'javascript:alert(1)', comment_id: 'stub-1' },
      }),
    )
    renderAt('/runs/run-2-aaaaaaaa')
    await screen.findByText('Completed')

    expect(screen.queryByRole('link', { name: /merge request/i })).not.toBeInTheDocument()
  })

  it('refreshes on demand', async () => {
    const user = userEvent.setup()
    vi.mocked(api.run).mockResolvedValue(runView())
    renderAt('/runs/run-2-aaaaaaaa')
    await screen.findByText('Completed')
    const calls = vi.mocked(api.run).mock.calls.length

    await user.click(screen.getByRole('button', { name: /refresh/i }))

    await vi.waitFor(() => expect(vi.mocked(api.run).mock.calls.length).toBeGreaterThan(calls))
  })
})

describe('RunPage timing', () => {
  it('shows the time the agent worked apart from the time it waited on a person', async () => {
    vi.mocked(api.run).mockResolvedValue(
      runView({
        steps: [
          stepRow({ step: 'plan', duration_ms: 4_000 }),
          stepRow({ step: 'approve_plan', duration_ms: 187_600 }),
          stepRow({ step: 'implement', duration_ms: 60_000 }),
        ],
      }),
    )
    renderAt('/runs/run-2-aaaaaaaa')

    expect(await screen.findByText('Agent worked 64.0s')).toBeInTheDocument()
    expect(screen.getByText('Waited on a person 187.6s')).toBeInTheDocument()
  })
})

describe('RunPage at a gate', () => {
  it('shows the waiting badge, the waiting step and the plan with its actions', async () => {
    vi.mocked(api.run).mockResolvedValue(awaitingPlan())
    renderAt('/runs/run-2-aaaaaaaa')

    expect(await screen.findByText('Waiting for approval')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Approve' })).toHaveFocus()
    expect(screen.getByRole('button', { name: 'Reject' })).toBeInTheDocument()
    expect(screen.getByText(/Sign the body with HMAC-SHA256/)).toBeInTheDocument()
    const steps = within(screen.getByRole('list', { name: 'Steps' })).getAllByRole('listitem')
    expect(steps[steps.length - 1]).toHaveAttribute('aria-current', 'step')
  })

  it('moves on when Approve is pressed, without waiting for the next poll', async () => {
    const user = userEvent.setup()
    vi.mocked(api.run)
      .mockResolvedValueOnce(awaitingPlan())
      .mockResolvedValue(
        awaitingPlan({
          state: 'RUNNING',
          gate: null,
          current_step: 'implement',
        }),
      )
    vi.mocked(api.act).mockResolvedValue({ state: 'RUNNING' })
    renderAt('/runs/run-2-aaaaaaaa')

    await user.click(await screen.findByRole('button', { name: 'Approve' }))

    expect(api.act).toHaveBeenCalledWith('run-2-aaaaaaaa', 'approve_plan', undefined)
    await vi.waitFor(() =>
      expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument(),
    )
    expect(screen.getByText('Running')).toBeInTheDocument()
  })

  it('shows the prompt box for the agent questions, and the plan after they are answered', async () => {
    const user = userEvent.setup()
    // The run moves on only once the answers are sent, however often the page polls it first.
    const afterAnswer = awaitingPlan({
      steps: [
        stepRow({ step: 'answer' }),
        stepRow({
          step: 'plan',
          iteration: 2,
          answers: [{ question: 'q', answer: 'a' }],
        }),
        stepRow({
          step: 'approve_plan',
          status: 'waiting',
          duration_ms: null,
        }),
      ],
    })
    vi.mocked(api.run).mockImplementation(async () =>
      vi.mocked(api.act).mock.calls.length ? afterAnswer : awaitingAnswer(),
    )
    vi.mocked(api.act).mockResolvedValue({ state: 'RUNNING' })
    renderAt('/runs/run-2-aaaaaaaa')

    expect(await screen.findByText('Waiting for your answer')).toBeInTheDocument()
    for (const chip of screen.getAllByRole('button', {
      name: /Use your best judgement/,
    }))
      await user.click(chip)
    await user.click(await screen.findByRole('button', { name: 'Send answers' }))

    await waitFor(() =>
      expect(api.act).toHaveBeenCalledWith('run-2-aaaaaaaa', 'answer', {
        answers: [
          { id: 'q1', text: 'Use your best judgement.' },
          { id: 'q2', text: 'Use your best judgement.' },
        ],
      }),
    )
    expect(await screen.findByRole('button', { name: 'Approve' })).toBeInTheDocument()
    expect(screen.queryByText('The agent has questions')).not.toBeInTheDocument()
  })

  it('shows the MR gate', async () => {
    vi.mocked(api.run).mockResolvedValue(awaitingMr())
    renderAt('/runs/run-2-aaaaaaaa')

    expect(await screen.findByText('Waiting for approval')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Request changes' })).toBeInTheDocument()
    expect(screen.getByRole('list', { name: 'Files changed' })).toBeInTheDocument()
  })

  it('shows the feedback on the new plan iteration after a rejection', async () => {
    vi.mocked(api.run).mockResolvedValue(
      awaitingPlan({
        steps: [
          stepRow({ step: 'fetch_ticket' }),
          stepRow({ step: 'plan' }),
          stepRow({ step: 'approve_plan' }),
          stepRow({ step: 'plan', iteration: 2, feedback: 'Too vague' }),
          stepRow({
            step: 'approve_plan',
            iteration: 2,
            status: 'waiting',
            duration_ms: null,
          }),
        ],
      }),
    )
    renderAt('/runs/run-2-aaaaaaaa')

    const steps = await screen.findByRole('list', { name: 'Steps' })
    expect(within(steps).getByText('“Too vague”')).toBeInTheDocument()
    expect(within(steps).getByText('Plan #2')).toBeInTheDocument()
  })

  it.each([
    ['a completed run', runView()],
    ['a running run', runView({ state: 'RUNNING', result: null, gate: null })],
  ])('offers no actions for %s', async (_name, view) => {
    vi.mocked(api.run).mockResolvedValue(view)
    renderAt('/runs/run-2-aaaaaaaa')
    await screen.findByRole('link', { name: '#2' })

    expect(
      screen.queryByRole('button', { name: /approve|reject|request changes/i }),
    ).not.toBeInTheDocument()
  })
})

describe('restarting a failed run', () => {
  const failed = () =>
    runView({
      state: 'FAILED',
      result: null,
      gate: null,
      current_step: 'open_mr',
      error: { step: 'open_mr', message: 'Validation Failed' },
    })

  it('offers Restart and Cancel beside the error, and Restart moves the run on', async () => {
    const user = userEvent.setup()
    vi.mocked(api.run)
      .mockResolvedValueOnce(failed())
      .mockResolvedValue(runView({ state: 'RUNNING', result: null, error: null, gate: null }))
    vi.mocked(api.act).mockResolvedValue({ state: 'RUNNING' })
    renderAt('/runs/run-2-aaaaaaaa')

    expect(await screen.findByText('The run failed at Open MR.')).toBeInTheDocument()
    expect(screen.getByText('Validation Failed')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeInTheDocument()
    // Cancel is the panel's own, so the header does not offer a second one.
    expect(screen.queryByRole('button', { name: 'Cancel run' })).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Restart' }))

    expect(api.act).toHaveBeenCalledWith('run-2-aaaaaaaa', 'restart', undefined)
    expect(await screen.findByText('Running')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Restart' })).not.toBeInTheDocument()
    expect(screen.queryByText('The run failed at Open MR.')).not.toBeInTheDocument()
  })
})

describe('isTerminal', () => {
  it.each([
    ['COMPLETED', true],
    ['FAILED', false],
    ['CANCELLED', true],
    ['RUNNING', false],
    ['AWAITING_PLAN_APPROVAL', false],
    ['AWAITING_ANSWER', false],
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

describe('cancelling a run', () => {
  it('is offered while the run is going, asks first, and sends cancel', async () => {
    const user = userEvent.setup()
    vi.mocked(api.run)
      .mockResolvedValueOnce(
        awaitingPlan({
          state: 'RUNNING',
          gate: null,
          current_step: 'implement',
        }),
      )
      .mockResolvedValue(runView({ state: 'CANCELLED', result: null, current_step: null }))
    vi.mocked(api.act).mockResolvedValue({ state: 'CANCELLED' })
    renderAt('/runs/run-2-aaaaaaaa')

    await user.click(await screen.findByRole('button', { name: 'Cancel run' }))
    expect(api.act).not.toHaveBeenCalled()
    await user.click(await screen.findByRole('button', { name: 'Yes, cancel it' }))

    expect(api.act).toHaveBeenCalledWith('run-2-aaaaaaaa', 'cancel', undefined)
    expect(await screen.findByText('Cancelled')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Cancel run' })).not.toBeInTheDocument()
  })

  it('can be backed out of', async () => {
    const user = userEvent.setup()
    vi.mocked(api.run).mockResolvedValue(awaitingPlan())
    renderAt('/runs/run-2-aaaaaaaa')

    await user.click(await screen.findByRole('button', { name: 'Cancel run' }))
    await user.click(screen.getByRole('button', { name: 'Keep running' }))

    expect(screen.getByRole('button', { name: 'Cancel run' })).toBeInTheDocument()
    expect(api.act).not.toHaveBeenCalled()
  })

  it('shows why a cancel failed', async () => {
    const user = userEvent.setup()
    vi.mocked(api.run).mockResolvedValue(awaitingPlan())
    vi.mocked(api.act).mockRejectedValue(
      new ApiError(409, { error: 'invalid_state', state: 'FAILED' }),
    )
    renderAt('/runs/run-2-aaaaaaaa')

    await user.click(await screen.findByRole('button', { name: 'Cancel run' }))
    await user.click(await screen.findByRole('button', { name: 'Yes, cancel it' }))

    expect(
      await screen.findByText(/Could not cancel: That no longer applies to the run as it is now\./),
    ).toBeInTheDocument()
  })

  it.each(['COMPLETED', 'FAILED', 'CANCELLED'] as const)(
    'is not offered once the run is %s',
    async (state) => {
      vi.mocked(api.run).mockResolvedValue(runView({ state }))
      renderAt('/runs/run-2-aaaaaaaa')
      await screen.findByRole('list', { name: 'Steps' })

      expect(screen.queryByRole('button', { name: 'Cancel run' })).not.toBeInTheDocument()
    },
  )
})

function summary(state: RunSummary['state']): RunSummary {
  return {
    run_id: 'run-2-aaaaaaaa',
    ticket_id: '2',
    ticket_key: '#2',
    title: 'Sign webhook payloads with HMAC-SHA256',
    state,
    current_step: null,
    spent_tokens: 0,
    total_tokens: 100000,
    cost_usd: null,
    started_at: '2026-10-10T12:00:00Z',
    updated_at: '2026-10-10T12:00:00Z',
    step_started_at: null,
  }
}

// The runs list polls every 5 seconds, so these tests only pass when a run action refreshes it itself.
describe('the Runs count after a run action', () => {
  it('drops after a cancel even while the list still reports the run open', async () => {
    const user = userEvent.setup()
    vi.mocked(api.runs)
      .mockResolvedValueOnce([summary('RUNNING')])
      .mockResolvedValue([summary('CANCELLED')])
    vi.mocked(api.run)
      .mockResolvedValueOnce(
        awaitingPlan({
          state: 'RUNNING',
          gate: null,
          current_step: 'implement',
        }),
      )
      .mockResolvedValue(runView({ state: 'CANCELLED', result: null, current_step: null }))
    vi.mocked(api.act).mockResolvedValue({ state: 'CANCELLED' })
    renderAt('/runs/run-2-aaaaaaaa')

    expect(await screen.findByLabelText('1 open')).toBeInTheDocument()
    await user.click(await screen.findByRole('button', { name: 'Cancel run' }))
    await user.click(await screen.findByRole('button', { name: 'Yes, cancel it' }))

    await waitFor(() => expect(screen.queryByLabelText('1 open')).not.toBeInTheDocument())
  })

  it('refreshes the list after a restart of a failed run', async () => {
    const user = userEvent.setup()
    vi.mocked(api.runs)
      .mockResolvedValueOnce([summary('FAILED')])
      .mockResolvedValue([summary('RUNNING')])
    vi.mocked(api.run).mockResolvedValue(
      runView({
        state: 'FAILED',
        result: null,
        error: { step: 'open_mr', message: 'boom' },
      }),
    )
    vi.mocked(api.act).mockResolvedValue({ state: 'RUNNING' })
    renderAt('/runs/run-2-aaaaaaaa')

    await screen.findByLabelText('1 open')
    const before = vi.mocked(api.runs).mock.calls.length
    await user.click(await screen.findByRole('button', { name: 'Restart' }))
    await waitFor(() =>
      expect(api.act).toHaveBeenCalledWith('run-2-aaaaaaaa', 'restart', undefined),
    )
    await waitFor(() => expect(vi.mocked(api.runs).mock.calls.length).toBeGreaterThan(before))
    expect(screen.getByLabelText('1 open')).toBeInTheDocument()
  })

  it('reads the metrics of an ended run whose workflow is gone, and draws the panel from them', async () => {
    vi.mocked(api.run).mockRejectedValue(new ApiError(404, { error: 'not_found' }))
    vi.mocked(api.runMetrics).mockResolvedValue(metrics)
    renderAt('/runs/run-2-6f163494')

    expect(await screen.findByTestId('breakdown-time-largest')).toHaveTextContent(
      'Approve plan took 34% of the time',
    )
    expect(api.runMetrics).toHaveBeenCalledWith('run-2-6f163494')
    expect(screen.queryByText(/was not found/)).not.toBeInTheDocument()
  })

  it('shows no not-found alert while the metrics of a gone run are still being read', async () => {
    vi.mocked(api.run).mockRejectedValue(new ApiError(404, { error: 'not_found' }))
    let answer: (value: RunMetrics) => void = () => {}
    vi.mocked(api.runMetrics).mockReturnValue(new Promise((resolve) => (answer = resolve)))
    renderAt('/runs/run-2-6f163494')

    expect(await screen.findByText('Loading run...')).toBeInTheDocument()
    await waitFor(() => expect(api.runMetrics).toHaveBeenCalled())
    expect(screen.getByText('Loading run...')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    answer(metrics)
    expect(await screen.findByTestId('breakdown-time-largest')).toBeInTheDocument()
    expect(api.runMetrics).toHaveBeenCalledTimes(1)
  })

  it('still says not found when the metrics do not know the run either', async () => {
    vi.mocked(api.run).mockRejectedValue(new ApiError(404, { error: 'not_found' }))
    vi.mocked(api.runMetrics).mockRejectedValue(new ApiError(404, { error: 'not_found' }))
    renderAt('/runs/run-9-deadbeef')

    expect(await screen.findByText('Run run-9-deadbeef was not found.')).toBeInTheDocument()
    expect(api.runMetrics).toHaveBeenCalledWith('run-9-deadbeef')
  })
})
