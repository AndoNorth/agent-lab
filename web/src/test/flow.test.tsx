import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { api } from '@/lib/api'
import type { RunView } from '@/lib/types'
import { awaitingMr, awaitingPlan, runView } from '@/test/fixtures'
import { restoreDefaults } from '@/test/mockApi'
import { renderAt } from '@/test/render'

vi.mock('@/lib/api', async (importActual) => {
  const actual = await importActual<typeof import('@/lib/api')>()
  const { apiMock } = await import('@/test/mockApi')
  return { ...actual, api: apiMock() }
})

// A run that moves only when the person acts, like the real one: plan gate, MR gate, completed.
function fakeRun() {
  const views: RunView[] = [awaitingPlan(), awaitingMr(), runView()]
  let at = 0
  vi.mocked(api.tickets).mockResolvedValue([
    {
      id: '2',
      key: '#2',
      title: 'Sign webhook payloads',
      url: null,
      status: 'ready',
      labels: [],
      type: 'Story',
      priority: 'Medium',
      project: 'HOOK',
    },
  ])
  vi.mocked(api.startRun).mockResolvedValue({ run_id: 'run-2-aaaaaaaa' })
  vi.mocked(api.run).mockImplementation(async () => views[at])
  vi.mocked(api.act).mockImplementation(async () => {
    at += 1
    return { state: 'RUNNING' }
  })
}

beforeEach(() => {
  vi.resetAllMocks()
  restoreDefaults(api as never)
})

describe('start, approve, approve', () => {
  it('takes a user from the start page to a completed run through both gates', async () => {
    const user = userEvent.setup()
    fakeRun()
    renderAt('/')

    await user.click(await screen.findByRole('radio', { name: /#2/ }))
    await user.click(screen.getByRole('radio', { name: /200k/ }))
    await user.click(screen.getByRole('button', { name: /start run/i }))

    expect(await screen.findByText(/Waiting for your approval of the plan/)).toBeInTheDocument()
    expect(api.act).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: 'Approve' }))

    expect(
      await screen.findByText(/Waiting for your approval of the merge request/),
    ).toBeInTheDocument()
    expect(api.act).toHaveBeenLastCalledWith('run-2-aaaaaaaa', 'approve_plan', undefined)
    await user.click(screen.getByRole('button', { name: 'Approve' }))

    expect(await screen.findByText('Completed')).toBeInTheDocument()
    expect(api.act).toHaveBeenLastCalledWith('run-2-aaaaaaaa', 'approve_mr', undefined)
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument()
  })
})
