import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { api } from '@/lib/api'
import type { ArtifactContent } from '@/lib/types'
import figure from '@/test/figure.drawio.svg?raw'
import { awaitingDecisions, decisionsArtifact, decisionsGate, specJsonOf } from '@/test/fixtures'
import { ActionPanel } from './ActionPanel'

// Intent: speccing story 7, a spec's figure opens fitted and switches to actual size by a press, a note on a selected
// figure goes with the round's answers, and the pair downloads.
vi.mock('@/lib/api', async (importActual) => {
  const actual = await importActual<typeof import('@/lib/api')>()
  const { apiMock } = await import('@/test/mockApi')
  return { ...actual, api: apiMock() }
})

function artifact(name: string, content: string): ArtifactContent {
  return { ...decisionsArtifact, name, content }
}

const withFigure = (version: number) =>
  artifact(
    'spec.json',
    JSON.stringify({
      ...JSON.parse(specJsonOf(version).content),
      figures: [
        {
          id: 'flow',
          title: 'How a message is signed',
          source: 'figure-flow.drawio',
          image: 'figure-flow.drawio.svg',
          changed: version === 2,
        },
      ],
    }),
  )

beforeEach(() => {
  vi.mocked(api.act).mockReset().mockResolvedValue({ state: 'RUNNING' })
  vi.mocked(api.artifact)
    .mockReset()
    .mockImplementation(async (_run, name) => {
      if (name === 'decisions.json') return decisionsArtifact
      if (name === 'spec.json') return withFigure(1)
      if (name === 'figure-flow.drawio.svg') return artifact(name, figure)
      return artifact(name, '<mxfile host="agent-lab"><diagram/></mxfile>')
    })
})

function renderRound() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const view = awaitingDecisions()
  const gate = {
    ...decisionsGate,
    artifacts: [...decisionsGate.artifacts, { name: 'spec.json', version: 1, sha256: 'j1' }],
  }
  return render(
    <QueryClientProvider client={client}>
      <ActionPanel view={{ ...view, gate } as typeof view} />
    </QueryClientProvider>,
  )
}

describe('a figure of the spec', () => {
  it('opens fitted to the window and switches to its actual size, and back, on each press', async () => {
    const user = userEvent.setup()
    renderRound()
    const picture = await screen.findByRole('img', { name: 'How a message is signed' })
    expect(picture).toHaveAttribute('data-size', 'fit')

    await user.click(
      screen.getByRole('button', { name: 'Show How a message is signed at actual size' }),
    )
    expect(picture).toHaveAttribute('data-size', 'actual')

    await user.click(
      screen.getByRole('button', { name: 'Fit How a message is signed to the window' }),
    )
    expect(picture).toHaveAttribute('data-size', 'fit')
  })

  it('pans by drag at actual size, and a drag does not switch the size back', async () => {
    const user = userEvent.setup()
    renderRound()
    await user.click(
      await screen.findByRole('button', { name: 'Show How a message is signed at actual size' }),
    )
    const frame = screen.getByTestId('figure-frame')
    frame.scrollLeft = 50

    fireEvent.pointerDown(frame, { clientX: 100, clientY: 100 })
    fireEvent.pointerMove(frame, { clientX: 70, clientY: 90 })
    fireEvent.pointerUp(frame)
    fireEvent.click(
      screen.getByRole('button', { name: 'Fit How a message is signed to the window' }),
    )

    expect(frame.scrollLeft).toBe(80)
    expect(screen.getByRole('img', { name: 'How a message is signed' })).toHaveAttribute(
      'data-size',
      'actual',
    )
  })

  it('shows the picture as an image, so a script in the file never runs', async () => {
    renderRound()
    const picture = await screen.findByRole('img', { name: 'How a message is signed' })

    expect(picture.tagName).toBe('IMG')
    expect(picture.getAttribute('src')).toMatch(/^data:image\/svg\+xml/)
  })

  it('sends a note on a selected figure with the round, and only the note with Redraw figures only', async () => {
    const user = userEvent.setup()
    renderRound()
    await user.click(await screen.findByRole('button', { name: 'Write a note on this figure' }))
    await user.type(
      screen.getByRole('textbox', { name: /What should change in How a message is signed/ }),
      'show the retry path',
    )

    await user.click(screen.getByRole('button', { name: 'Redraw figures only' }))
    expect(api.act).toHaveBeenLastCalledWith('run-2-aaaaaaaa', 'answer_decisions', {
      answers: [],
      figure_notes: [{ figure_id: 'flow', text: 'show the retry path' }],
    })

    await user.click(screen.getByRole('button', { name: 'Send answers' }))
    expect(vi.mocked(api.act).mock.lastCall?.[2]).toMatchObject({
      figure_notes: [{ figure_id: 'flow', text: 'show the retry path' }],
    })
  })

  it('sends no note when the figure was selected and left empty', async () => {
    const user = userEvent.setup()
    renderRound()
    await user.click(await screen.findByRole('button', { name: 'Write a note on this figure' }))
    await user.click(screen.getByRole('button', { name: 'Send answers' }))

    expect(vi.mocked(api.act).mock.lastCall?.[2]).not.toHaveProperty('figure_notes')
  })

  it('offers the pair to download, named for the figure', async () => {
    renderRound()
    const link = await screen.findByRole('link', { name: 'Download flow.drawio.svg' })

    expect(link).toHaveAttribute('download', 'flow.drawio.svg')
    expect(screen.getByRole('button', { name: 'Download flow.drawio' })).toBeInTheDocument()
  })
})
