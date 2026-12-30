import { screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { api } from '@/lib/api'
import { liveProfile, restoreDefaults } from '@/test/mockApi'
import { renderAt } from '@/test/render'
import { profileLabel } from '@/lib/format'

vi.mock('@/lib/api', async (importActual) => {
  const actual = await importActual<typeof import('@/lib/api')>()
  const { apiMock } = await import('@/test/mockApi')
  return { ...actual, api: apiMock() }
})

beforeEach(() => {
  vi.resetAllMocks()
  restoreDefaults(api as never)
  vi.mocked(api.tickets).mockResolvedValue([])
})

vi.mock('@/lib/version', () => ({ engineVersion: '0.1.0+3.g1a2b3c4' }))

describe('engine version', () => {
  it('shows the version the web app was built from in the header', async () => {
    renderAt('/')

    expect(await screen.findByText('v0.1.0+3.g1a2b3c4')).toBeInTheDocument()
  })
})

describe('profile pill', () => {
  it('shows the live providers and the implement model', async () => {
    renderAt('/')

    expect(
      await screen.findByText('LIVE · github/github · ollama/gemma4:latest'),
    ).toBeInTheDocument()
  })

  it('shows MOCK for the mock profile', async () => {
    vi.mocked(api.profile).mockResolvedValue({
      ...liveProfile,
      profile: 'mock',
      model_implement: 'mock/fixed',
    })
    renderAt('/')

    expect(await screen.findByText('MOCK')).toBeInTheDocument()
  })

  it('is absent when the profile cannot be read, and the page still works', async () => {
    vi.mocked(api.profile).mockRejectedValue(new Error('offline'))
    renderAt('/')

    expect(await screen.findByText('No tickets available.')).toBeInTheDocument()
    expect(screen.queryByText(/LIVE|MOCK/)).not.toBeInTheDocument()
  })

  it('leaves the model out when none is reported', () => {
    expect(profileLabel({ ...liveProfile, model_implement: null })).toBe('LIVE · github/github')
  })
})
