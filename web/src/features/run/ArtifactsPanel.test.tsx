import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { api, ApiError } from '@/lib/api'
import { awaitingInvestigation, runView } from '@/test/fixtures'
import { ArtifactsPanel } from './ArtifactsPanel'

vi.mock('@/lib/api', async (importActual) => {
  const actual = await importActual<typeof import('@/lib/api')>()
  const { apiMock } = await import('@/test/mockApi')
  return { ...actual, api: apiMock() }
})

const version = (n: number, writer: 'session' | 'engine', step: string) => ({
  name: 'x',
  version: n,
  sha256: `sha${n}`,
  size: 100 * n,
  writer,
  step,
  job_id: '',
  at: 1,
})

function renderPanel(view = awaitingInvestigation()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <ArtifactsPanel view={view} />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.mocked(api.artifacts).mockReset()
  vi.mocked(api.artifact).mockReset()
})

describe('ArtifactsPanel', () => {
  it('shows nothing for a run that stored no artifact', async () => {
    vi.mocked(api.artifacts).mockResolvedValue({ run_id: 'run-2-aaaaaaaa', artifacts: [] })
    const { container } = renderPanel(runView())

    await vi.waitFor(() => expect(api.artifacts).toHaveBeenCalled())
    expect(container).toBeEmptyDOMElement()
  })

  it('lists each artifact with a link to every version', async () => {
    vi.mocked(api.artifacts).mockResolvedValue({
      run_id: 'run-2-aaaaaaaa',
      artifacts: [
        {
          name: 'investigation.md',
          current: 2,
          versions: [version(1, 'session', 'investigate'), version(2, 'session', 'investigate')],
        },
        {
          name: 'feedback.json',
          current: 1,
          versions: [version(1, 'engine', 'approve_investigation')],
        },
      ],
    })
    renderPanel()

    const list = await screen.findByRole('list', { name: 'Artifacts' })
    const items = within(list).getAllByRole('listitem')
    expect(items).toHaveLength(2)
    expect(within(items[0]).getByRole('link', { name: 'version 2' })).toHaveAttribute(
      'href',
      '/webhook/run-artifact?id=run-2-aaaaaaaa&name=investigation.md&version=2',
    )
    expect(within(items[0]).getAllByRole('link')).toHaveLength(2)
    expect(within(items[1]).getByText('feedback.json')).toBeInTheDocument()
  })

  describe('preview', () => {
    const listed = () =>
      vi.mocked(api.artifacts).mockResolvedValue({
        run_id: 'run-2-aaaaaaaa',
        artifacts: [
          {
            name: 'investigation.md',
            current: 2,
            versions: [version(1, 'session', 'investigate'), version(2, 'session', 'investigate')],
          },
          { name: 'feedback.json', current: 1, versions: [version(1, 'engine', 'approve')] },
        ],
      })

    it('offers Preview on the latest markdown version only, never on json', async () => {
      listed()
      renderPanel()

      const items = within(await screen.findByRole('list', { name: 'Artifacts' })).getAllByRole(
        'listitem',
      )
      expect(within(items[0]).getAllByRole('button', { name: 'Preview' })).toHaveLength(1)
      expect(within(items[1]).queryByRole('button', { name: 'Preview' })).toBeNull()
    })

    it('fetches the latest version only when opened, and renders it as markdown', async () => {
      listed()
      vi.mocked(api.artifact).mockResolvedValue({
        ...version(2, 'session', 'investigate'),
        content: '## Findings\n\n| A | B |\n|---|---|\n| 1 | 2 |',
      })
      renderPanel()

      await userEvent.click(await screen.findByRole('button', { name: 'Preview' }))

      expect(await screen.findByRole('heading', { name: 'Findings' })).toBeInTheDocument()
      expect(screen.getByRole('table')).toBeInTheDocument()
      expect(api.artifact).toHaveBeenCalledWith('run-2-aaaaaaaa', 'investigation.md', 2)
      await userEvent.click(screen.getByRole('button', { name: 'Hide preview' }))
      expect(screen.queryByRole('heading', { name: 'Findings' })).toBeNull()
    })

    it('says it is loading, then shows an error when the read fails', async () => {
      listed()
      let fail: (error: Error) => void = () => {}
      vi.mocked(api.artifact).mockReturnValue(new Promise((_, reject) => (fail = reject)))
      renderPanel()

      await userEvent.click(await screen.findByRole('button', { name: 'Preview' }))
      expect(screen.getByText('Loading the preview...')).toBeInTheDocument()

      fail(new ApiError(500, {}))
      expect(await screen.findByRole('alert')).toHaveTextContent('could not be loaded')
    })
  })
})
