import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { api, ApiError } from '@/lib/api'
import type { Baseline } from '@/lib/types'
import {
  awaitingInvestigation,
  awaitingMr,
  awaitingPlan,
  investigationArtifact,
  investigationGate,
  runView,
} from '@/test/fixtures'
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

function renderPanel(view = awaitingPlan()) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return render(
    <QueryClientProvider client={client}>
      <ActionPanel view={view} />
    </QueryClientProvider>,
  )
}

describe('ActionPanel at the plan gate', () => {
  it('shows the plan and its confidence', () => {
    renderPanel()

    expect(screen.getByText(/Waiting for your approval of the plan/)).toBeInTheDocument()
    expect(screen.getByText('Confidence 90%')).toBeInTheDocument()
    expect(screen.getByText(/Sign the body with HMAC-SHA256/)).toBeInTheDocument()
  })

  // Intent (issue #174): the person sees at the plan gate what the base commit looked like before the run touched it.
  it.each<[Baseline, RegExp]>([
    [
      { status: 'complete', red: 2, total: 5, failing: ['make lint'] },
      /2 of 5 checks are already red on the base commit/,
    ],
    [{ status: 'complete', red: 0, total: 3 }, /all 3 checks pass on the base commit/],
    [{ status: 'incomplete', red: 0, total: 3, failing: ['make test'] }, /Baseline incomplete/],
    [
      { status: 'none', reason: 'the target has no verify commands' },
      /No baseline: the target has no verify commands/,
    ],
  ])('reads the baseline %j', (baseline, words) => {
    renderPanel(
      awaitingPlan({
        gate: { kind: 'plan', plan_md: '## Plan\n1. Do it', confidence: 0.9, baseline },
      }),
    )

    expect(within(screen.getByTestId('baseline-note')).getByText(words)).toBeInTheDocument()
  })

  it('shows no baseline note for a run without the baseline step', () => {
    renderPanel()

    expect(screen.queryByTestId('baseline-note')).not.toBeInTheDocument()
  })

  it('pre-focuses Approve, with Reject beside it', () => {
    renderPanel()

    expect(screen.getByRole('button', { name: 'Approve' })).toHaveFocus()
    expect(screen.getAllByRole('button').map((b) => b.textContent)).toEqual(['Approve', 'Reject'])
  })

  it('approves with one click and sends no payload', async () => {
    const user = userEvent.setup()
    renderPanel()

    await user.click(screen.getByRole('button', { name: 'Approve' }))

    expect(api.act).toHaveBeenCalledWith('run-2-aaaaaaaa', 'approve_plan', undefined)
  })

  it('opens the feedback dialog for Reject without sending anything yet', async () => {
    const user = userEvent.setup()
    renderPanel()

    await user.click(screen.getByRole('button', { name: 'Reject' }))

    const dialog = screen.getByRole('dialog', { name: 'Reject the plan' })
    expect(within(dialog).getByRole('textbox', { name: 'Feedback' })).toHaveFocus()
    expect(api.act).not.toHaveBeenCalled()
  })

  it('fills the feedback box from a chip and sends it', async () => {
    const user = userEvent.setup()
    renderPanel()
    await user.click(screen.getByRole('button', { name: 'Reject' }))
    const dialog = screen.getByRole('dialog')

    await user.click(within(dialog).getByRole('button', { name: 'Too vague' }))
    expect(within(dialog).getByRole('textbox', { name: 'Feedback' })).toHaveValue('Too vague')
    await user.click(within(dialog).getByRole('button', { name: 'Send and re-plan' }))

    expect(api.act).toHaveBeenCalledWith('run-2-aaaaaaaa', 'reject_plan', { feedback: 'Too vague' })
    await vi.waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('keeps typed detail and adds a chip after it', async () => {
    const user = userEvent.setup()
    renderPanel()
    await user.click(screen.getByRole('button', { name: 'Reject' }))
    const dialog = screen.getByRole('dialog')
    const box = within(dialog).getByRole('textbox', { name: 'Feedback' })

    await user.type(box, 'No mention of retries')
    await user.click(within(dialog).getByRole('button', { name: 'Missing tests' }))

    expect(box).toHaveValue('No mention of retries. Missing tests')
  })

  it('replaces one chip with another instead of stacking them', async () => {
    const user = userEvent.setup()
    renderPanel()
    await user.click(screen.getByRole('button', { name: 'Reject' }))
    const dialog = screen.getByRole('dialog')

    await user.click(within(dialog).getByRole('button', { name: 'Too vague' }))
    await user.click(within(dialog).getByRole('button', { name: 'Wrong scope' }))

    expect(within(dialog).getByRole('textbox', { name: 'Feedback' })).toHaveValue('Wrong scope')
  })

  it('will not send empty feedback', async () => {
    const user = userEvent.setup()
    renderPanel()
    await user.click(screen.getByRole('button', { name: 'Reject' }))
    const dialog = screen.getByRole('dialog')
    const send = within(dialog).getByRole('button', { name: 'Send and re-plan' })
    expect(send).toBeDisabled()

    await user.type(within(dialog).getByRole('textbox', { name: 'Feedback' }), '   ')

    expect(send).toBeDisabled()
  })

  it('closes the dialog on Cancel and on Escape without sending, and puts focus back on Reject', async () => {
    const user = userEvent.setup()
    renderPanel()
    const reject = screen.getByRole('button', { name: 'Reject' })

    await user.click(reject)
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(reject).toHaveFocus()

    await user.click(reject)
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(api.act).not.toHaveBeenCalled()
  })

  it('shows a clear message in the dialog and keeps it open when the action no longer applies', async () => {
    const user = userEvent.setup()
    vi.mocked(api.act).mockRejectedValue(
      new ApiError(409, { error: 'invalid_state', state: 'AWAITING_MR_REVIEW' }),
    )
    renderPanel()
    await user.click(screen.getByRole('button', { name: 'Reject' }))
    const dialog = screen.getByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: 'Too vague' }))

    await user.click(within(dialog).getByRole('button', { name: 'Send and re-plan' }))

    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'no longer applies (the run is awaiting mr review)',
    )
  })

  it('shows the error beside the buttons when Approve fails', async () => {
    const user = userEvent.setup()
    vi.mocked(api.act).mockRejectedValue(new ApiError(503, { error: 'worker_unavailable' }))
    renderPanel()

    await user.click(screen.getByRole('button', { name: 'Approve' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Could not send the action: The worker is offline, so nothing was changed. Runs already going are safe.',
    )
  })

  it('disables the buttons while an action is in flight', async () => {
    const user = userEvent.setup()
    let release: (value: { state: 'RUNNING' }) => void = () => {}
    vi.mocked(api.act).mockReturnValue(new Promise((resolve) => (release = resolve)))
    renderPanel()

    await user.click(screen.getByRole('button', { name: 'Approve' }))

    expect(screen.getByRole('button', { name: 'Approve' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Reject' })).toBeDisabled()
    release({ state: 'RUNNING' })
  })
})

describe('ActionPanel at the MR gate', () => {
  it('shows the MR link, summary, commits and files changed', () => {
    renderPanel(awaitingMr())

    expect(screen.getByText(/Waiting for your approval of the merge request/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /merge request/i })).toHaveAttribute(
      'href',
      'https://github.com/acme/sandbox/pull/17',
    )
    expect(screen.getByText('Signs webhook payloads with HMAC-SHA256.')).toBeInTheDocument()
    expect(screen.getByText(/1 commit · 2 files changed/)).toBeInTheDocument()
    const files = within(screen.getByRole('list', { name: 'Files changed' })).getAllByRole(
      'listitem',
    )
    expect(files).toHaveLength(2)
    expect(files[0]).toHaveTextContent('src/signing.py')
    expect(files[0]).toHaveTextContent('+24')
    expect(files[0]).toHaveTextContent('-3')
  })

  it('counts commits after a change request', () => {
    const view = awaitingMr()
    if (view.gate?.kind === 'mr') view.gate = { ...view.gate, commits: 2 }

    renderPanel(view)

    expect(screen.getByText(/2 commits/)).toBeInTheDocument()
  })

  it('pre-focuses Approve, with Request changes beside it', () => {
    renderPanel(awaitingMr())

    expect(screen.getByRole('button', { name: 'Approve' })).toHaveFocus()
    expect(screen.getAllByRole('button').map((b) => b.textContent)).toEqual([
      'Approve',
      'Request changes',
    ])
  })

  it('approves the MR', async () => {
    const user = userEvent.setup()
    renderPanel(awaitingMr())

    await user.click(screen.getByRole('button', { name: 'Approve' }))

    expect(api.act).toHaveBeenCalledWith('run-2-aaaaaaaa', 'approve_mr', undefined)
  })

  it('requests changes with feedback from a chip', async () => {
    const user = userEvent.setup()
    renderPanel(awaitingMr())

    await user.click(screen.getByRole('button', { name: 'Request changes' }))
    const dialog = screen.getByRole('dialog', { name: 'Request changes' })
    await user.click(within(dialog).getByRole('button', { name: 'Missing tests' }))
    await user.click(within(dialog).getByRole('button', { name: 'Send and rework' }))

    expect(api.act).toHaveBeenCalledWith('run-2-aaaaaaaa', 'request_changes', {
      feedback: 'Missing tests',
    })
  })

  it('only links the merge request when it is an http(s) url', () => {
    const view = awaitingMr()
    if (view.gate?.kind === 'mr') view.gate = { ...view.gate, mr_url: 'javascript:alert(1)' }

    renderPanel(view)

    expect(screen.queryByRole('link', { name: /merge request/i })).not.toBeInTheDocument()
  })
})

function failedView() {
  return runView({
    state: 'FAILED',
    result: null,
    gate: null,
    error: { step: 'open_mr', message: 'Validation Failed' },
  })
}

describe('ActionPanel for a failed run', () => {
  it('says which step Restart runs again, and what it keeps', () => {
    renderPanel(failedView())

    expect(screen.getByText('Restart or cancel the run')).toBeInTheDocument()
    expect(screen.getByText(/Restart runs the Open MR step again/)).toBeInTheDocument()
    expect(screen.getByText(/not redone/)).toBeInTheDocument()
  })

  it('pre-focuses Restart, with Cancel beside it, though a failed run has no gate', () => {
    renderPanel(failedView())

    expect(screen.getByRole('button', { name: 'Restart' })).toHaveFocus()
    expect(screen.getAllByRole('button').map((b) => b.textContent)).toEqual(['Restart', 'Cancel'])
    expect(screen.getByRole('button', { name: 'Restart' })).toBeEnabled()
  })

  it('restarts with one click and sends no payload', async () => {
    const user = userEvent.setup()
    renderPanel(failedView())

    await user.click(screen.getByRole('button', { name: 'Restart' }))

    expect(api.act).toHaveBeenCalledWith('run-2-aaaaaaaa', 'restart', undefined)
  })

  it('cancels with one click', async () => {
    const user = userEvent.setup()
    renderPanel(failedView())

    await user.click(screen.getByRole('button', { name: 'Cancel' }))

    expect(api.act).toHaveBeenCalledWith('run-2-aaaaaaaa', 'cancel', undefined)
  })

  it('shows why a restart was refused', async () => {
    const user = userEvent.setup()
    vi.mocked(api.act).mockRejectedValue(
      new ApiError(409, { error: 'invalid_state', state: 'RUNNING' }),
    )
    renderPanel(failedView())

    await user.click(screen.getByRole('button', { name: 'Restart' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(
      /no longer applies \(the run is running\)/,
    )
  })
})

describe('ActionPanel in every other state', () => {
  it.each(['RUNNING', 'PAUSED', 'BUDGET_EXCEEDED', 'CANCELLED', 'COMPLETED', 'UNKNOWN'] as const)(
    'renders nothing in %s',
    (state) => {
      const { container } = renderPanel(runView({ state, gate: null }))

      expect(container).toBeEmptyDOMElement()
      expect(screen.queryByRole('button')).not.toBeInTheDocument()
    },
  )
})

describe('ActionPanel at the investigation gate', () => {
  beforeEach(() => {
    vi.mocked(api.artifact).mockReset().mockResolvedValue(investigationArtifact)
  })

  it('shows the stored findings as markdown, with the size the session proposed', async () => {
    renderPanel(awaitingInvestigation())

    expect(screen.getByText(/Waiting for your approval of the investigation/)).toBeInTheDocument()
    expect(await screen.findByRole('heading', { name: 'Findings' })).toBeInTheDocument()
    expect(api.artifact).toHaveBeenCalledWith('run-2-aaaaaaaa', 'investigation.md', 2)
    expect(screen.getByText('hooks.py:12').tagName).toBe('CODE')
    expect(screen.getByRole('radio', { name: 'medium' })).toBeChecked()
    expect(screen.getByText(/bug · version 2 · at 0123456/)).toBeInTheDocument()
  })

  it('renders nothing from the model as html or as an image', async () => {
    const { container } = renderPanel(awaitingInvestigation())
    await screen.findByRole('heading', { name: 'Findings' })

    expect(container.querySelector('script')).toBeNull()
    expect(container.querySelector('img')).toBeNull()
  })

  it('approves without a size when the person leaves it alone', async () => {
    const user = userEvent.setup()
    renderPanel(awaitingInvestigation())
    await screen.findByRole('heading', { name: 'Findings' })

    await user.click(screen.getByRole('button', { name: 'Approve' }))

    expect(api.act).toHaveBeenCalledWith('run-2-aaaaaaaa', 'approve_investigation', undefined)
  })

  it('approves with the size the person changed it to', async () => {
    const user = userEvent.setup()
    renderPanel(awaitingInvestigation())
    await screen.findByRole('heading', { name: 'Findings' })

    await user.click(screen.getByRole('radio', { name: 'large' }))
    await user.click(screen.getByRole('button', { name: 'Approve' }))

    expect(api.act).toHaveBeenCalledWith('run-2-aaaaaaaa', 'approve_investigation', {
      size: 'large',
    })
  })

  it('sends the findings back with feedback and the size', async () => {
    const user = userEvent.setup()
    renderPanel(awaitingInvestigation())
    await screen.findByRole('heading', { name: 'Findings' })
    await user.click(screen.getByRole('radio', { name: 'small' }))

    await user.click(screen.getByRole('button', { name: 'Send back' }))
    const dialog = screen.getByRole('dialog', { name: 'Send the findings back' })
    await user.type(within(dialog).getByRole('textbox', { name: 'Feedback' }), 'Check retries')
    await user.click(within(dialog).getByRole('button', { name: 'Send and investigate again' }))

    expect(api.act).toHaveBeenCalledWith('run-2-aaaaaaaa', 'request_changes', {
      feedback: 'Check retries',
      size: 'small',
    })
  })

  it('offers only Approve once the findings were sent back as often as allowed', async () => {
    renderPanel(awaitingInvestigation({ gate: { ...investigationGate, reworks_left: 0 } }))
    await screen.findByRole('heading', { name: 'Findings' })

    expect(screen.getAllByRole('button').map((b) => b.textContent)).toEqual(['Approve'])
    expect(screen.getByText(/sent back as often as allowed/)).toBeInTheDocument()
  })

  it('says so when the findings cannot be loaded', async () => {
    vi.mocked(api.artifact).mockRejectedValue(new ApiError(404, { error: 'not_found' }))
    renderPanel(awaitingInvestigation())

    expect(await screen.findByRole('alert')).toHaveTextContent('could not be loaded')
  })
})
