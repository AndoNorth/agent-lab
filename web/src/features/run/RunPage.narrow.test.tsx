import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { api } from '@/lib/api'
import { awaitingPlan, runView } from '@/test/fixtures'
import { restoreDefaults } from '@/test/mockApi'
import { renderAt } from '@/test/render'

vi.mock('@/lib/api', async (importActual) => {
  const actual = await importActual<typeof import('@/lib/api')>()
  const { apiMock } = await import('@/test/mockApi')
  return { ...actual, api: apiMock() }
})

beforeEach(() => {
  vi.resetAllMocks()
  restoreDefaults(api as never)
  // Under 720px wide.
  vi.stubGlobal('matchMedia', () => ({
    matches: true,
    addEventListener: () => {},
    removeEventListener: () => {},
  }))
})

afterEach(() => vi.unstubAllGlobals())

describe('RunPage on a narrow screen', () => {
  it('puts the action first and folds the steps into one line that says where the run is', async () => {
    vi.mocked(api.run).mockResolvedValue(awaitingPlan())
    renderAt('/runs/run-2-aaaaaaaa')

    const action = await screen.findByRole('button', { name: 'Approve' })
    const summary = screen.getByText(/Step 3 of 7: Approve plan/)
    expect(summary.closest('details')).not.toHaveAttribute('open')
    // The action panel comes before the steps in the page.
    expect(action.compareDocumentPosition(summary) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    // The side card is not there as well, so the steps are listed once.
    expect(screen.getAllByRole('list', { name: 'Steps' })).toHaveLength(1)
  })

  it('keeps Cancel in a sticky bar instead of the header', async () => {
    const user = userEvent.setup()
    vi.mocked(api.run).mockResolvedValue(awaitingPlan())
    renderAt('/runs/run-2-aaaaaaaa')

    const cancel = await screen.findByRole('button', { name: 'Cancel run' })
    expect(cancel.parentElement).toHaveClass('sticky', 'bottom-0')
    expect(screen.getAllByRole('button', { name: 'Cancel run' })).toHaveLength(1)

    await user.click(cancel)
    expect(screen.getByRole('button', { name: 'Yes, cancel it' })).toBeInTheDocument()
  })

  it('offers Pause in the bar while the run works, and no bar once it is finished', async () => {
    vi.mocked(api.run).mockResolvedValue(runView({ state: 'RUNNING', current_step: 'implement' }))
    const { unmount } = renderAt('/runs/run-2-aaaaaaaa')
    const pause = await screen.findByRole('button', { name: 'Pause' })
    expect(pause.parentElement).toHaveClass('sticky')
    unmount()

    vi.mocked(api.run).mockResolvedValue(runView())
    renderAt('/runs/run-2-aaaaaaaa')
    await screen.findByText('Completed')
    expect(screen.queryByRole('button', { name: 'Cancel run' })).not.toBeInTheDocument()
    expect(document.querySelector('.sticky')).toBeNull()
    expect(screen.getByText('5 of 7 steps done')).toBeInTheDocument()
  })
})
