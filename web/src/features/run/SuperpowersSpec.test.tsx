import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { api } from '@/lib/api'
import { artifactOf, awaitingSpec, specGate, specJsonOf } from '@/test/fixtures'
import { ActionPanel } from './ActionPanel'

// Intent: speccing story 6, a superpowers run shows the spec's sections and the person's calls, and no plan.
vi.mock('@/lib/api', async (importActual) => {
  const actual = await importActual<typeof import('@/lib/api')>()
  const { apiMock } = await import('@/test/mockApi')
  return { ...actual, api: apiMock() }
})

const SPEC = [
  '---',
  'factory:',
  '  domains: [backend]',
  '---',
  '',
  '## Intent',
  'Receivers can verify that a webhook came from us.',
  '',
  '## Goals',
  '- Sign every delivery',
  '',
  '## Approaches considered',
  'Shared secret or a key pair.',
  '',
  '## Design',
  'Sign the body in the sender.',
].join('\n')

beforeEach(() => {
  vi.mocked(api.artifact)
    .mockReset()
    .mockImplementation(async (_run, name, version) => {
      if (name === 'spec.md') return artifactOf('spec.md', version ?? 2, SPEC)
      const file = JSON.parse(specJsonOf(version ?? 2).content)
      file.decisions[1].approaches = true
      file.decisions[1].tier = 'ask'
      file.decisions[1].answered_by = 'person'
      return artifactOf('spec.json', version ?? 2, JSON.stringify(file))
    })
})

function renderGate(template: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const gate = {
    ...specGate,
    artifacts: [...specGate.artifacts, { name: 'spec.json', version: 2, sha256: 'j2' }],
  }
  return render(
    <QueryClientProvider client={client}>
      <ActionPanel
        view={awaitingSpec({ gate, pipeline: { id: 'shaped', spec_template: template } })}
      />
    </QueryClientProvider>,
  )
}

describe('the superpowers spec view', () => {
  it('shows each section of the spec and the calls the person made, approaches first, with no plan', async () => {
    renderGate('superpowers')

    const doc = await screen.findByRole('article', { name: 'Superpowers spec' })
    const headings = within(doc)
      .getAllByRole('heading', { level: 3 })
      .map((h) => h.textContent)
    expect(headings).toEqual(['Intent', 'Goals', 'Approaches considered', 'Design', 'Your calls'])
    expect(
      within(doc).getByText('Receivers can verify that a webhook came from us.'),
    ).toBeInTheDocument()

    const calls = within(screen.getByRole('region', { name: 'Your calls' })).getAllByRole(
      'listitem',
    )
    expect(calls[0]).toHaveTextContent('Which header carries it?')
    expect(calls[0]).toHaveTextContent('Approaches')
    expect(calls[0]).toHaveTextContent('X-Signature')
    expect(calls[1]).toHaveTextContent('Which algorithm signs the body?')
    expect(calls[1]).toHaveTextContent('Ed25519')
    expect(screen.queryByText(/plan/i)).not.toBeInTheDocument()
  })

  it('leaves a decision cards run on the marked draft', async () => {
    renderGate('decision-cards')

    expect(await screen.findByLabelText('Draft spec')).toBeInTheDocument()
    expect(screen.queryByRole('article', { name: 'Superpowers spec' })).not.toBeInTheDocument()
  })
})
