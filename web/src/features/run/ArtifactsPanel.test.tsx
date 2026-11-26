import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { api } from '@/lib/api'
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

beforeEach(() => vi.mocked(api.artifacts).mockReset())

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
})
