import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { api, ApiError } from '@/lib/api'
import { implementRow, runView, traceEntry } from '@/test/fixtures'
import { renderAt } from '@/test/render'

vi.mock('@/lib/api', async (importActual) => {
  const actual = await importActual<typeof import('@/lib/api')>()
  const { apiMock } = await import('@/test/mockApi')
  return { ...actual, api: apiMock() }
})

const ENTRIES = [
  traceEntry({
    seq: 1,
    kind: 'tool_call',
    tool: 'Read',
    category: 'read',
    summary: 'Read src/acme/billing.py',
    args: { file_path: 'src/acme/billing.py' },
  }),
  traceEntry({
    seq: 2,
    kind: 'tool_result',
    tool: 'Read',
    category: 'read',
    summary: '1 def total()',
    result: '1 def total(items):\n2     return sum(items)',
    ok: true,
    ref: 1,
  }),
  traceEntry({
    seq: 3,
    kind: 'tool_call',
    tool: 'Bash',
    category: 'bash',
    summary: 'Bash: python -m pytest -q',
    args: { command: 'python -m pytest -q' },
  }),
  traceEntry({
    seq: 4,
    kind: 'tool_result',
    tool: 'Bash',
    category: 'bash',
    summary: 'FAILED',
    result: '1 failed, 4 passed',
    ok: false,
    ref: 3,
  }),
  traceEntry({
    seq: 5,
    kind: 'text',
    tool: null,
    category: null,
    summary: 'The rounding is wrong.',
    result: 'The rounding is wrong, so I will fix it.',
  }),
]

function show(rows = [implementRow()], overrides = {}) {
  vi.mocked(api.run).mockResolvedValue(runView({ steps: rows, ...overrides }))
  renderAt('/runs/run-2-aaaaaaaa')
}

beforeEach(() => {
  vi.mocked(api.run).mockReset()
  vi.mocked(api.runTrace).mockReset()
  vi.mocked(api.runTrace).mockResolvedValue({ entries: ENTRIES })
})

describe('tool calls of the implement step', () => {
  it('is folded, and does not fetch the trace until it is opened', async () => {
    show()

    const toggle = await screen.findByRole('button', { name: /Tool calls \(12\)/ })

    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(api.runTrace).not.toHaveBeenCalled()
    expect(screen.queryByRole('list', { name: 'Tool calls' })).not.toBeInTheDocument()
  })

  it('shows the model on the step and in the activity card', async () => {
    show()

    await screen.findByRole('button', { name: /Tool calls/ })

    const step = within(screen.getByRole('list', { name: 'Steps' })).getByText(/gemma4:latest/)
    expect(step).toHaveTextContent('ollama/gemma4:latest · 54,000 tokens · 9 turns · 12 tool calls')
    expect(screen.getByText(/Implement · ollama\/gemma4:latest · 9 turns/)).toBeInTheDocument()
  })

  it('lists each call with its outcome once opened, and each call opens to its arguments and output', async () => {
    const user = userEvent.setup()
    show()
    await user.click(await screen.findByRole('button', { name: /Tool calls/ }))

    const list = await screen.findByRole('list', { name: 'Tool calls' })
    expect(api.runTrace).toHaveBeenCalledWith('run-2-aaaaaaaa', 'implement', 1)
    const rows = within(list).getAllByRole('listitem')
    expect(rows).toHaveLength(3)
    expect(rows[0]).toHaveTextContent('Read src/acme/billing.py')
    expect(rows[0]).toHaveTextContent('ok')
    expect(rows[1]).toHaveTextContent('Bash: python -m pytest -q')
    expect(rows[1]).toHaveTextContent('failed')
    expect(screen.queryByText(/file_path/)).not.toBeInTheDocument()

    await user.click(within(rows[0]).getByRole('button'))
    expect(within(rows[0]).getByText(/file_path: src\/acme\/billing.py/)).toBeInTheDocument()
    expect(within(rows[0]).getByText(/return sum\(items\)/)).toBeInTheDocument()

    await user.click(within(rows[1]).getByRole('button'))
    expect(within(rows[1]).getByText('Error')).toBeInTheDocument()
    expect(within(rows[1]).getByText('1 failed, 4 passed')).toBeInTheDocument()
  })

  it('shows the agent remarks as a note that opens to what it said', async () => {
    const user = userEvent.setup()
    show()
    await user.click(await screen.findByRole('button', { name: /Tool calls/ }))

    await user.click(await screen.findByRole('button', { name: /The rounding is wrong\./ }))

    expect(screen.getByText('The rounding is wrong, so I will fix it.')).toBeInTheDocument()
  })

  it('says so when a running call has no output yet', async () => {
    const user = userEvent.setup()
    vi.mocked(api.runTrace).mockResolvedValue({ entries: [ENTRIES[0]] })
    show(
      [
        implementRow({
          status: 'running',
          duration_ms: null,
          detail: { job_id: 'run-2-aaaaaaaa-implement-1' },
        }),
      ],
      { state: 'RUNNING', current_step: 'implement', result: null },
    )
    await user.click(await screen.findByRole('button', { name: 'Tool calls' }))

    const row = within(await screen.findByRole('list', { name: 'Tool calls' })).getByRole(
      'listitem',
    )

    expect(row).toHaveTextContent('running')
  })

  it('explains an empty trace and a trace that cannot be loaded', async () => {
    const user = userEvent.setup()
    vi.mocked(api.runTrace).mockResolvedValue({ entries: [] })
    show()
    await user.click(await screen.findByRole('button', { name: /Tool calls/ }))
    expect(await screen.findByText('No tool calls yet.')).toBeInTheDocument()
  })

  it('shows the reason when the trace cannot be loaded', async () => {
    const user = userEvent.setup()
    vi.mocked(api.runTrace).mockRejectedValue(new ApiError(503, { error: 'runner_unavailable' }))
    show()
    await user.click(await screen.findByRole('button', { name: /Tool calls/ }))

    expect(await screen.findByRole('alert')).toHaveTextContent('The agent runner is not answering')
  })

  it('is not offered for a step that ran no agent job', async () => {
    show([runView().steps[1]])

    await screen.findByRole('list', { name: 'Steps' })

    expect(screen.queryByRole('button', { name: /Tool calls/ })).not.toBeInTheDocument()
  })

  it('has one card per implement iteration', async () => {
    show([
      implementRow(),
      implementRow({
        iteration: 2,
        detail: {
          job_id: 'run-2-aaaaaaaa-implement-2',
          model: 'ollama/gemma4:latest',
          tool_calls: 3,
        },
      }),
    ])

    expect(await screen.findAllByRole('button', { name: /Tool calls/ })).toHaveLength(2)
  })
})
