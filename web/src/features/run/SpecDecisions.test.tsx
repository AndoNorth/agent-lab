import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { api } from '@/lib/api'
import { awaitingSpec, specGate, specJsonOf, specV2 } from '@/test/fixtures'
import { ActionPanel } from './ActionPanel'

// Intent: speccing story 5, the full list of decisions filtered by tier, Reopen, and the version compare.
vi.mock('@/lib/api', async (importActual) => {
  const actual = await importActual<typeof import('@/lib/api')>()
  const { apiMock } = await import('@/test/mockApi')
  return { ...actual, api: apiMock() }
})

beforeEach(() => {
  vi.mocked(api.act).mockReset().mockResolvedValue({ state: 'RUNNING' })
  vi.mocked(api.artifact)
    .mockReset()
    .mockImplementation(async (_run, name, version) =>
      name === 'spec.json' ? specJsonOf(version ?? 2) : specV2,
    )
})

function renderGate(reopenable?: string[]) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const gate = {
    ...specGate,
    ...(reopenable ? { reopenable } : {}),
    artifacts: [...specGate.artifacts, { name: 'spec.json', version: 2, sha256: 'j2' }],
  }
  return render(
    <QueryClientProvider client={client}>
      <ActionPanel view={awaitingSpec({ gate })} />
    </QueryClientProvider>,
  )
}

async function openList(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByText(/All decisions \(3\)/))
}

describe('the full list of decisions', () => {
  it('lists every decision and filters them by who settles each', async () => {
    const user = userEvent.setup()
    renderGate()
    await openList(user)

    const list = screen.getByRole('list', { name: 'Decisions' })
    expect(within(list).getAllByRole('listitem')).toHaveLength(3)
    expect(within(list).getByText('Ed25519 (you)')).toBeInTheDocument()
    expect(within(list).getByText('X-Signature (the agent)')).toBeInTheDocument()
    expect(within(list).getByText('Source: hooks/send.py:1')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Agent calls (1)' }))
    expect(within(list).getAllByRole('listitem')).toHaveLength(1)
    expect(within(list).getByText('Which header carries it?')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Agent calls (1)' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
  })

  it('offers Reopen only for the decisions the gate names, and sends their id', async () => {
    const user = userEvent.setup()
    renderGate(['d2'])
    await openList(user)

    expect(screen.queryByRole('button', { name: /Reopen Which algorithm/ })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Reopen Which header carries it?' }))

    expect(api.act).toHaveBeenCalledWith(expect.any(String), 'reopen_decisions', {
      decisions: ['d2'],
    })
  })

  it('shows what version 2 changed against version 1', async () => {
    const user = userEvent.setup()
    renderGate()
    await openList(user)

    const diff = await screen.findByRole('list', { name: 'Differences' })
    expect(diff).toHaveTextContent('Which algorithm signs the body?')
    expect(diff).toHaveTextContent('status open to closed; answer no answer to Ed25519')
  })
})
