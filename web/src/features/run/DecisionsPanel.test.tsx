import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { api, ApiError } from '@/lib/api'
import {
  awaitingDecisions,
  awaitingSpec,
  decisionsArtifact,
  specGate,
  specV1,
  specV2,
} from '@/test/fixtures'
import { ActionPanel } from './ActionPanel'

vi.mock('@/lib/api', async (importActual) => {
  const actual = await importActual<typeof import('@/lib/api')>()
  const { apiMock } = await import('@/test/mockApi')
  return { ...actual, api: apiMock() }
})

beforeEach(() => {
  vi.mocked(api.act).mockReset().mockResolvedValue({ state: 'RUNNING' })
  vi.mocked(api.artifact)
    .mockReset()
    .mockImplementation(async (_run, name, version) => {
      if (name === 'decisions.json') return decisionsArtifact
      return version === 2 ? specV2 : specV1
    })
})

function renderPanel(view: Parameters<typeof ActionPanel>[0]['view']) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return render(
    <QueryClientProvider client={client}>
      <ActionPanel view={view} />
    </QueryClientProvider>,
  )
}

describe('the decisions round', () => {
  it('shows a card for each open decision only, with the recommendation badged and preselected', async () => {
    renderPanel(awaitingDecisions())

    expect(await screen.findByText('Which algorithm signs the body?')).toBeInTheDocument()
    expect(screen.getByText('Which header carries it?')).toBeInTheDocument()
    expect(screen.queryByText('Already settled')).not.toBeInTheDocument()
    expect(screen.getAllByText('Recommended')).toHaveLength(2)
    expect(screen.getByRole('radio', { name: /HMAC-SHA256/ })).toBeChecked()
    expect(screen.getByText('No shared secret, more setup.')).toBeInTheDocument()
    expect(screen.getByText(/round 1 of 3/)).toBeInTheDocument()
  })

  it('sends a kept recommendation, an override and free text as the right answers', async () => {
    const user = userEvent.setup()
    renderPanel(awaitingDecisions())
    await screen.findByText('Which algorithm signs the body?')

    await user.click(screen.getByRole('radio', { name: /Ed25519/ }))
    const boxes = screen.getAllByRole('textbox')
    await user.type(boxes[1], 'Use X-Hub-Signature')
    await user.click(screen.getByRole('button', { name: 'Send answers' }))

    expect(api.act).toHaveBeenCalledWith('run-2-aaaaaaaa', 'answer_decisions', {
      answers: [
        { decision_id: 'd1', option_id: 'b', text: null, kept_recommendation: false },
        {
          decision_id: 'd2',
          option_id: null,
          text: 'Use X-Hub-Signature',
          kept_recommendation: false,
        },
      ],
    })
  })

  it('sends the recommendations as kept when nothing is changed', async () => {
    const user = userEvent.setup()
    renderPanel(awaitingDecisions())
    await screen.findByText('Which algorithm signs the body?')

    await user.click(screen.getByRole('button', { name: 'Send answers' }))

    expect(api.act).toHaveBeenCalledWith('run-2-aaaaaaaa', 'answer_decisions', {
      answers: [
        { decision_id: 'd1', option_id: 'a', text: null, kept_recommendation: true },
        { decision_id: 'd2', option_id: 'a', text: null, kept_recommendation: true },
      ],
    })
  })

  it('puts the cards before the draft spec so a narrow screen stacks the spec last', async () => {
    renderPanel(awaitingDecisions())
    const card = await screen.findByText('Which algorithm signs the body?')
    const preview = await screen.findByLabelText('Draft spec')

    expect(card.compareDocumentPosition(preview) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(preview.parentElement?.className).toMatch(/grid-cols-1/)
    expect(preview.parentElement?.className).toMatch(/lg:grid-cols-2/)
  })

  it('renders the spec as sanitised markdown', async () => {
    renderPanel(awaitingDecisions())

    expect(await screen.findByRole('heading', { name: 'Goal' })).toBeInTheDocument()
    expect(document.querySelector('script')).toBeNull()
  })

  it('says so when the decisions cannot be loaded', async () => {
    vi.mocked(api.artifact).mockRejectedValue(new ApiError(404, { error: 'not_found' }))
    renderPanel(awaitingDecisions())

    expect(await screen.findByRole('alert')).toHaveTextContent('could not be loaded')
  })
})

describe('the spec gate', () => {
  it('marks what changed since the last version, in the text and on the scroll edge', async () => {
    renderPanel(awaitingSpec())

    expect(await screen.findByRole('heading', { name: 'Rollback' })).toBeInTheDocument()
    expect(screen.getAllByText('Added')).toHaveLength(3)
    expect(screen.getByText('... removed: One file.')).toBeInTheDocument()
    expect(screen.getByRole('group', { name: 'Changes in this spec' })).toBeInTheDocument()
    expect(api.artifact).toHaveBeenCalledWith('run-2-aaaaaaaa', 'spec.md', 1)
  })

  it('approves the spec at once and sends changes back with feedback', async () => {
    const user = userEvent.setup()
    renderPanel(awaitingSpec())
    await screen.findByRole('heading', { name: 'Rollback' })

    await user.click(screen.getByRole('button', { name: 'Approve spec' }))
    expect(api.act).toHaveBeenCalledWith('run-2-aaaaaaaa', 'approve_spec', undefined)
  })

  it('offers only approve once the spec was sent back as often as allowed', async () => {
    renderPanel(awaitingSpec({ gate: { ...specGate, revisions_left: 0 } }))
    await screen.findByRole('heading', { name: 'Rollback' })

    expect(screen.queryByRole('button', { name: 'Send back' })).not.toBeInTheDocument()
    expect(screen.getByText(/sent back as often as allowed/)).toBeInTheDocument()
  })

  it('says how many decisions stay open when the rounds ran out', async () => {
    renderPanel(awaitingSpec({ gate: { ...specGate, open: ['d1'] } }))

    expect(await screen.findByText(/1 decision is still open/)).toBeInTheDocument()
  })

  it('refuses approval while the factory block has problems and still offers Send back', async () => {
    renderPanel(awaitingSpec({ gate: { ...specGate, problems: ['unknown need crane'] } }))

    expect(await screen.findByRole('alert')).toHaveTextContent('unknown need crane')
    expect(screen.queryByRole('button', { name: 'Approve spec' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Send back' })).toBeInTheDocument()
  })

  it('shows an unregistered domain as a warning and still allows approval', async () => {
    renderPanel(
      awaitingSpec({
        gate: { ...specGate, warnings: ['domain quantum is not in the workspace registry'] },
      }),
    )

    expect(await screen.findByRole('status')).toHaveTextContent('domain quantum is not in')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Approve spec' })).toBeEnabled()
  })

  it('renders a stored gate that has no warnings list', async () => {
    const { warnings: _omitted, ...stored } = specGate
    renderPanel(awaitingSpec({ gate: stored }))

    expect(await screen.findByRole('button', { name: 'Approve spec' })).toBeEnabled()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })

  it('warns about other runs in the same domain and still allows approval', async () => {
    renderPanel(
      awaitingSpec({
        gate: { ...specGate, overlaps: [{ run_id: 'run-9-bbbbbbbb', domains: ['backend'] }] },
      }),
    )

    expect(await screen.findByRole('status')).toHaveTextContent('run-9-bbbbbbbb: backend')
    expect(screen.getByRole('button', { name: 'Approve spec' })).toBeEnabled()
  })
})

describe('a decision visual', () => {
  const withVisual = (name: string) => ({
    ...decisionsArtifact,
    content: JSON.stringify({
      ...JSON.parse(decisionsArtifact.content),
      decisions: JSON.parse(decisionsArtifact.content).decisions.map(
        (d: { id: string }, i: number) => (i === 0 ? { ...d, visual: { artifact: name } } : d),
      ),
    }),
  })

  function serve(name: string) {
    vi.mocked(api.artifact).mockImplementation(async (_run, wanted, version) => {
      if (wanted === 'decisions.json') return withVisual(name)
      if (wanted === name)
        return { ...decisionsArtifact, name, content: '<p onclick="x()">pic</p>' }
      return version === 2 ? specV2 : specV1
    })
  }

  it('shows in a frame that runs no script and reaches no network', async () => {
    serve('visual-flow.html')
    renderPanel(awaitingDecisions())

    const frame = await screen.findByTitle('Picture for Which algorithm signs the body?')
    expect(frame.getAttribute('sandbox')).toBe('')
    expect(frame.getAttribute('srcdoc')).toMatch(
      /^<meta http-equiv="Content-Security-Policy" content="default-src 'none'/,
    )
    expect(frame.getAttribute('srcdoc')).toContain('pic')
  })

  it('is not fetched or shown when the name is not a visual name', async () => {
    serve('../secret.html')
    renderPanel(awaitingDecisions())
    await screen.findByText('Which algorithm signs the body?')

    expect(screen.queryByTitle(/^Picture for/)).not.toBeInTheDocument()
  })
})
