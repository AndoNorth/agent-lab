import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { api } from '@/lib/api'
import type { ArtifactContent } from '@/lib/types'
import { SpecPreview } from './SpecPreview'

vi.mock('@/lib/api', async (importActual) => {
  const actual = await importActual<typeof import('@/lib/api')>()
  const { apiMock } = await import('@/test/mockApi')
  return { ...actual, api: apiMock() }
})

const v1 = '## Goal\n\nSign the request body with a shared key.\n\n## Scope\n\nOne file only.\n'
const v2 = '## Goal\n\nSign the request body with a rotating key.\n\n## Notes\n\nNew section.\n'

const artifactOf = (name: string, version: number, content: string): ArtifactContent => ({
  name,
  version,
  sha256: `${name}-${version}`,
  size: content.length,
  writer: 'session',
  step: 'shape',
  job_id: `job-${version}`,
  at: 1_790_000_000,
  content,
})

function show(version: number, texts: Record<number, string>) {
  vi.mocked(api.artifact)
    .mockReset()
    .mockImplementation(async (_run, name, v) => artifactOf(name, v ?? 1, texts[v ?? 1]))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <SpecPreview runId="run-1" version={version} />
    </QueryClientProvider>,
  )
}

beforeEach(() => vi.clearAllMocks())

describe('SpecPreview', () => {
  it('shows no markers for the first round', async () => {
    show(1, { 1: v1 })

    expect(await screen.findByRole('heading', { name: 'Goal' })).toBeInTheDocument()
    expect(screen.queryByText('Added')).not.toBeInTheDocument()
    expect(screen.queryByRole('group', { name: 'Changes in this spec' })).not.toBeInTheDocument()
  })

  it('shows no markers when the spec is identical to the last one', async () => {
    show(2, { 1: v1, 2: v1 })

    expect(await screen.findByText(/no changes since version 1/)).toBeInTheDocument()
    expect(screen.queryByRole('group', { name: 'Changes in this spec' })).not.toBeInTheDocument()
  })

  it('labels added, edited and removed blocks and underlines the changed words', async () => {
    const { container } = show(2, { 1: v1, 2: v2 })

    expect(await screen.findByText('Edited')).toBeInTheDocument()
    expect(container.querySelector('ins')).toHaveTextContent('rotating')
    expect(screen.getAllByText('Added').length).toBeGreaterThan(0)
    expect(screen.getByText('... removed: Scope: One file only.')).toBeInTheDocument()
  })

  it('expands a removed row to the old text on click', async () => {
    const user = userEvent.setup()
    show(2, { 1: v1, 2: v2 })

    await user.click(await screen.findByRole('button', { name: /removed: Scope: One file only/ }))
    expect(screen.getAllByText('One file only.').length).toBeGreaterThan(0)
  })

  it('offers one labelled tick per change group on the scroll edge', async () => {
    show(2, { 1: v1, 2: v2 })

    const strip = await screen.findByRole('group', { name: 'Changes in this spec' })
    const ticks = strip.querySelectorAll('button')
    expect(ticks.length).toBeGreaterThan(0)
    expect(ticks[0]).toHaveAccessibleName(/change 1 of/)
  })
})
