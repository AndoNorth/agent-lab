import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { api, ApiError } from '@/lib/api'
import type { RunState, RunSummary, TargetList, TicketSummary } from '@/lib/types'
import { runView } from '@/test/fixtures'
import { restoreDefaults, sandboxOnly } from '@/test/mockApi'
import { renderAt } from '@/test/render'

vi.mock('@/lib/api', async (importActual) => {
  const actual = await importActual<typeof import('@/lib/api')>()
  const { apiMock } = await import('@/test/mockApi')
  return { ...actual, api: apiMock() }
})

const tickets: TicketSummary[] = [
  {
    id: 'HOOK-102',
    key: 'HOOK-102',
    title: 'Sign webhook payloads',
    url: null,
    status: 'ready',
    type: 'Story',
    priority: 'Medium',
    labels: [],
    project: 'HOOK',
  },
  {
    id: 'BILL-203',
    key: 'BILL-203',
    title: 'Add a currency field',
    url: null,
    status: 'ready',
    type: 'Task',
    priority: 'Low',
    labels: [],
    project: 'BILL',
  },
]

function openRun(key: string, state: RunState, overrides: Partial<RunSummary> = {}): RunSummary {
  return {
    run_id: `run-${key}-cccccccc`,
    ticket_id: key,
    ticket_key: key,
    title: `Title of ${key}`,
    state,
    current_step: null,
    spent_tokens: 0,
    total_tokens: 100_000,
    cost_usd: 0,
    started_at: '2026-10-16T12:00:00Z',
    updated_at: '2026-10-16T12:05:00Z',
    ...overrides,
  }
}

beforeEach(() => {
  vi.resetAllMocks()
  restoreDefaults(api as never)
  vi.mocked(api.tickets).mockResolvedValue(tickets)
})

describe('StartPage', () => {
  it('groups tickets by project', async () => {
    renderAt('/')

    expect(await screen.findByRole('group', { name: 'HOOK' })).toBeInTheDocument()
    expect(screen.getByRole('group', { name: 'BILL' })).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: /HOOK-102/ })).toBeInTheDocument()
  })

  it('groups tickets by team and shows the tracker status on each', async () => {
    vi.mocked(api.tickets).mockResolvedValue([
      { ...tickets[0], team: 'Syntrix - Backend', tracker_status: 'To Do' },
      {
        ...tickets[1],
        team: 'Syntrix - Infrastructure',
        tracker_status: 'To Do',
      },
    ])
    renderAt('/')

    const backend = await screen.findByRole('group', {
      name: 'Syntrix - Backend',
    })
    expect(within(backend).getByRole('radio', { name: /HOOK-102/ })).toBeInTheDocument()
    expect(within(backend).getByText('To Do')).toBeInTheDocument()
    const infra = screen.getByRole('group', {
      name: 'Syntrix - Infrastructure',
    })
    expect(within(infra).getByRole('radio', { name: /BILL-203/ })).toBeInTheDocument()
    expect(screen.queryByRole('group', { name: 'HOOK' })).not.toBeInTheDocument()
  })

  it('keeps Start disabled until a ticket and a preset are chosen', async () => {
    const user = userEvent.setup()
    renderAt('/')
    const start = await screen.findByRole('button', { name: /start run/i })
    expect(start).toBeDisabled()

    await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))
    expect(start).toBeDisabled()

    await user.click(screen.getByRole('radio', { name: /200k/ }))
    expect(start).toBeEnabled()
  })

  it('shows the plan and implement split of the chosen preset', async () => {
    const user = userEvent.setup()
    renderAt('/')

    await user.click(await screen.findByRole('radio', { name: /100k/ }))

    expect(screen.getByText(/Plan 30,000/)).toBeInTheDocument()
    expect(screen.getByText(/Implement 70,000/)).toBeInTheDocument()
  })

  it('starts the run and opens its page', async () => {
    const user = userEvent.setup()
    vi.mocked(api.startRun).mockResolvedValue({ run_id: 'run-2-aaaaaaaa' })
    vi.mocked(api.run).mockResolvedValue(runView())
    renderAt('/')

    await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))
    await user.click(screen.getByRole('radio', { name: /200k/ }))
    await user.click(screen.getByRole('button', { name: /start run/i }))

    await waitFor(() => expect(api.startRun).toHaveBeenCalledWith('HOOK-102', '200k'))
    expect(await screen.findByText('run-2-aaaaaaaa')).toBeInTheDocument()
  })

  it('locks the selection while the start request is in flight, then opens the run', async () => {
    const user = userEvent.setup()
    let resolveStart: (value: { run_id: string }) => void = () => {}
    vi.mocked(api.startRun).mockReturnValue(new Promise((resolve) => (resolveStart = resolve)))
    vi.mocked(api.run).mockResolvedValue(runView())
    renderAt('/')

    await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))
    await user.click(screen.getByRole('radio', { name: /200k/ }))
    await user.click(screen.getByRole('button', { name: /start run/i }))

    expect(screen.getByRole('button', { name: /starting/i })).toBeDisabled()
    expect(screen.getByRole('radio', { name: /BILL-203/ })).toBeDisabled()
    expect(screen.getByRole('radio', { name: /100k/ })).toBeDisabled()

    resolveStart({ run_id: 'run-2-aaaaaaaa' })
    expect(await screen.findByText('run-2-aaaaaaaa')).toBeInTheDocument()
  })

  it('keeps the selection and shows the error when starting fails', async () => {
    const user = userEvent.setup()
    vi.mocked(api.startRun).mockRejectedValue(new ApiError(503, { error: 'worker_unavailable' }))
    renderAt('/')

    await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))
    await user.click(screen.getByRole('radio', { name: /200k/ }))
    await user.click(screen.getByRole('button', { name: /start run/i }))

    expect(await screen.findByRole('alert')).toHaveTextContent('worker is offline')
    expect(screen.getByRole('radio', { name: /HOOK-102/ })).toBeChecked()
    expect(screen.getByRole('radio', { name: /200k/ })).toBeChecked()
  })

  it('clears a stale start error when the selection changes', async () => {
    const user = userEvent.setup()
    vi.mocked(api.startRun).mockRejectedValue(new ApiError(503, { error: 'worker_unavailable' }))
    renderAt('/')

    await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))
    await user.click(screen.getByRole('radio', { name: /200k/ }))
    await user.click(screen.getByRole('button', { name: /start run/i }))
    await screen.findByRole('alert')

    await user.click(screen.getByRole('radio', { name: /BILL-203/ }))

    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('says when there are no tickets', async () => {
    vi.mocked(api.tickets).mockResolvedValue([])
    renderAt('/')

    expect(await screen.findByText('No tickets available.')).toBeInTheDocument()
  })

  it('explains when the tickets cannot be loaded', async () => {
    vi.mocked(api.tickets).mockRejectedValue(new ApiError(502, { error: 'upstream_unreachable' }))
    renderAt('/')

    expect(await screen.findByRole('alert')).toHaveTextContent('The server answered 502')
  })

  it('shows one unlabelled group for a tracker with no projects', async () => {
    vi.mocked(api.tickets).mockResolvedValue([
      {
        id: '7',
        key: '#7',
        title: 'Fix the footer',
        url: null,
        status: 'ready',
        labels: [],
      },
    ])
    renderAt('/')

    const group = await screen.findByRole('group', { name: 'Tickets' })
    expect(group).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: /#7/ })).toBeInTheDocument()
    expect(screen.queryByText('undefined')).not.toBeInTheDocument()
  })

  it('links to the running run when the ticket is already busy', async () => {
    const user = userEvent.setup()
    vi.mocked(api.startRun).mockRejectedValue(
      new ApiError(409, {
        error: 'ticket_busy',
        run_id: 'run-HOOK-102-bbbbbbbb',
      }),
    )
    renderAt('/')

    await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))
    await user.click(screen.getByRole('radio', { name: /200k/ }))
    await user.click(screen.getByRole('button', { name: /start run/i }))

    expect(await screen.findByRole('alert')).toHaveTextContent('already has a run in progress')
    expect(screen.getByRole('link', { name: 'Open it' })).toHaveAttribute(
      'href',
      '/runs/run-HOOK-102-bbbbbbbb',
    )
  })

  it('says which cap refused a start and keeps the selection', async () => {
    const user = userEvent.setup()
    vi.mocked(api.startRun).mockRejectedValue(
      new ApiError(429, {
        error: 'rate_cap',
        used: 5,
        cap: 5,
        retry_after_s: 600,
      }),
    )
    renderAt('/')

    await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))
    await user.click(screen.getByRole('radio', { name: /200k/ }))
    await user.click(screen.getByRole('button', { name: /start run/i }))

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Run cap reached: 5 of 5 runs started in the last hour. The next slot frees up in 10 min.',
    )
    expect(screen.getByRole('radio', { name: /HOOK-102/ })).toBeChecked()
  })

  it('shows how many runs the hour has used', async () => {
    renderAt('/')

    expect(await screen.findByText('Runs this hour: 1 of 5')).toBeInTheDocument()
  })

  describe('run state per ticket', () => {
    it('shows Ready on a ready ticket and the state on a ticket with an open run', async () => {
      vi.mocked(api.runs).mockResolvedValue([
        openRun('RUN-1', 'RUNNING', { current_step: 'implement' }),
        openRun('ASK-1', 'AWAITING_PLAN_APPROVAL', {
          current_step: 'approve_plan',
        }),
        openRun('PAU-1', 'PAUSED'),
        openRun('BUD-1', 'BUDGET_EXCEEDED'),
        openRun('FAI-1', 'FAILED'),
        openRun('OLD-1', 'COMPLETED'),
      ])
      renderAt('/')

      const open = await screen.findByRole('group', { name: 'Open runs' })
      const rows = within(open).getAllByRole('listitem')
      expect(rows).toHaveLength(5)
      expect(rows[0]).toHaveTextContent('RUN-1')
      expect(rows[0]).toHaveTextContent('Implement, step 4 of 7')
      expect(rows[0]).toHaveTextContent('Running')
      expect(rows[1]).toHaveTextContent('Waiting on you')
      expect(rows[1]).toHaveTextContent('Plan approval')
      expect(rows[2]).toHaveTextContent('Paused')
      expect(rows[3]).toHaveTextContent('Budget exceeded')
      expect(rows[4]).toHaveTextContent('Failed')
      expect(screen.getAllByText('Ready')).toHaveLength(2)
      expect(screen.queryByText('OLD-1')).not.toBeInTheDocument()
    })

    it('cannot select a ticket with an open run, and links Open run to it', async () => {
      vi.mocked(api.runs).mockResolvedValue([openRun('HOOK-102', 'RUNNING')])
      renderAt('/')

      const link = await screen.findByRole('link', { name: 'Open run' })
      expect(link).toHaveAttribute('href', '/runs/run-HOOK-102-cccccccc')
      expect(screen.queryByRole('radio', { name: /HOOK-102/ })).not.toBeInTheDocument()
      expect(screen.getByRole('radio', { name: /BILL-203/ })).toBeInTheDocument()
    })

    it('opens the run and returns home through the breadcrumb', async () => {
      const user = userEvent.setup()
      vi.mocked(api.runs).mockResolvedValue([openRun('HOOK-102', 'FAILED')])
      vi.mocked(api.run).mockResolvedValue(runView({ run_id: 'run-HOOK-102-cccccccc' }))
      renderAt('/')

      await user.click(await screen.findByRole('link', { name: 'Open run' }))
      const crumb = await screen.findByRole('navigation', {
        name: 'Breadcrumb',
      })
      expect(within(crumb).getByRole('link', { name: 'Runs' })).toHaveAttribute('href', '/runs')

      await user.click(within(crumb).getByRole('link', { name: 'Start' }))
      expect(await screen.findByText('Pick a ticket')).toBeInTheDocument()
    })

    it('drops a selected ticket that got an open run', async () => {
      const user = userEvent.setup()
      renderAt('/')
      await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))
      await user.click(screen.getByRole('radio', { name: /200k/ }))
      expect(screen.getByRole('button', { name: /start run/i })).toBeEnabled()

      vi.mocked(api.runs).mockResolvedValue([openRun('HOOK-102', 'RUNNING')])
      vi.mocked(api.startRun).mockRejectedValue(
        new ApiError(409, {
          error: 'ticket_busy',
          run_id: 'run-HOOK-102-cccccccc',
        }),
      )
      await user.click(screen.getByRole('button', { name: /start run/i }))

      expect(await screen.findByRole('link', { name: 'Open it' })).toBeInTheDocument()
      await waitFor(() =>
        expect(screen.queryByRole('radio', { name: /HOOK-102/ })).not.toBeInTheDocument(),
      )
      expect(screen.getByRole('button', { name: /start run/i })).toBeDisabled()
    })
  })

  it('counts the open runs on the Runs tab', async () => {
    vi.mocked(api.runs).mockResolvedValue([
      openRun('A-1', 'RUNNING'),
      openRun('A-2', 'FAILED'),
      openRun('A-3', 'COMPLETED'),
    ])
    renderAt('/')

    expect(await screen.findByLabelText('2 open')).toBeInTheDocument()
  })

  it('hides the count when no run is open', async () => {
    renderAt('/')
    await screen.findByText('Pick a ticket')

    expect(screen.queryByLabelText(/open$/)).not.toBeInTheDocument()
  })

  describe('per-run Claude token', () => {
    const TOKEN = 'sk-ant-oat01-secret-value'

    async function pickTicketAndBudget(user: ReturnType<typeof userEvent.setup>) {
      await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))
      await user.click(screen.getByRole('radio', { name: /200k/ }))
    }

    beforeEach(() => {
      vi.mocked(api.startRun).mockResolvedValue({ run_id: 'run-2-aaaaaaaa' })
      vi.mocked(api.run).mockResolvedValue(runView())
      vi.mocked(api.postSecret).mockResolvedValue({
        handle: 'h-1',
        expires_in_s: 3600,
      })
      localStorage.clear()
      sessionStorage.clear()
    })

    it('posts the token to /secrets and starts the run with only the handle', async () => {
      const user = userEvent.setup()
      renderAt('/')
      await pickTicketAndBudget(user)
      await user.type(screen.getByLabelText(/claude token/i), `  ${TOKEN}  `)
      await user.selectOptions(screen.getByLabelText(/model/i), 'opus')
      await user.click(screen.getByRole('button', { name: /start run/i }))

      await waitFor(() =>
        expect(api.startRun).toHaveBeenCalledWith('HOOK-102', '200k', {
          secretHandle: 'h-1',
          claudeModel: 'opus',
        }),
      )
      expect(api.postSecret).toHaveBeenCalledWith(TOKEN)
      expect(JSON.stringify(vi.mocked(api.startRun).mock.calls)).not.toContain(TOKEN)
    })

    it('sends the chosen reasoning effort with the token, and none when left at the default', async () => {
      const user = userEvent.setup()
      renderAt('/')
      await pickTicketAndBudget(user)
      expect(screen.getByLabelText(/reasoning effort/i)).toHaveValue('')
      await user.type(screen.getByLabelText(/claude token/i), TOKEN)
      await user.selectOptions(screen.getByLabelText(/reasoning effort/i), 'high')
      await user.click(screen.getByRole('button', { name: /start run/i }))

      await waitFor(() =>
        expect(api.startRun).toHaveBeenCalledWith('HOOK-102', '200k', {
          secretHandle: 'h-1',
          claudeModel: 'haiku',
          claudeEffort: 'high',
        }),
      )
    })

    it('omits the effort when it is left at the model default', async () => {
      const user = userEvent.setup()
      renderAt('/')
      await pickTicketAndBudget(user)
      await user.type(screen.getByLabelText(/claude token/i), TOKEN)
      await user.click(screen.getByRole('button', { name: /start run/i }))

      await waitFor(() =>
        expect(api.startRun).toHaveBeenCalledWith('HOOK-102', '200k', {
          secretHandle: 'h-1',
          claudeModel: 'haiku',
        }),
      )
    })

    it('reuses the stored handle when the server refuses the start, and stores no second token', async () => {
      vi.mocked(api.startRun).mockRejectedValueOnce(new ApiError(503, { error: 'worker_offline' }))
      const user = userEvent.setup()
      renderAt('/')
      await pickTicketAndBudget(user)
      await user.type(screen.getByLabelText(/claude token/i), TOKEN)
      await user.click(screen.getByRole('button', { name: /start run/i }))
      expect(await screen.findByText(/stored for one retry/i)).toBeInTheDocument()

      await user.click(screen.getByRole('button', { name: /start run/i }))

      await waitFor(() => expect(api.startRun).toHaveBeenCalledTimes(2))
      expect(api.postSecret).toHaveBeenCalledTimes(1)
      expect(vi.mocked(api.startRun).mock.calls[1]).toEqual([
        'HOOK-102',
        '200k',
        { secretHandle: 'h-1', claudeModel: 'haiku' },
      ])
    })

    it('drops a handle the server says it no longer knows, so a retry needs the token again', async () => {
      vi.mocked(api.startRun).mockRejectedValueOnce(
        new ApiError(400, { error: 'invalid secret_handle' }),
      )
      const user = userEvent.setup()
      renderAt('/')
      await pickTicketAndBudget(user)
      await user.type(screen.getByLabelText(/claude token/i), TOKEN)
      await user.click(screen.getByRole('button', { name: /start run/i }))
      await waitFor(() => expect(api.startRun).toHaveBeenCalledTimes(1))

      expect(screen.queryByText(/stored for one retry/i)).not.toBeInTheDocument()
    })

    it('sends the run owner label with a start, and leaves it out when empty', async () => {
      const user = userEvent.setup()
      renderAt('/')
      await pickTicketAndBudget(user)
      await user.type(screen.getByLabelText(/run for/i), '  ando  ')
      await user.click(screen.getByRole('button', { name: /start run/i }))
      await waitFor(() =>
        expect(api.startRun).toHaveBeenCalledWith('HOOK-102', '200k', {
          owner: 'ando',
        }),
      )
    })

    it('uses a password field that does not autocomplete', async () => {
      renderAt('/')
      const input = await screen.findByLabelText(/claude token/i)
      expect(input).toHaveAttribute('type', 'password')
      expect(input).toHaveAttribute('autocomplete', 'off')
    })

    it('offers haiku, sonnet and opus with haiku first', async () => {
      renderAt('/')
      const select = await screen.findByLabelText(/model/i)
      expect(
        within(select)
          .getAllByRole('option')
          .map((o) => o.textContent),
      ).toEqual(['haiku', 'sonnet', 'opus'])
      expect(select).toHaveValue('haiku')
    })

    it('clears the token field after submit, also when storing it failed', async () => {
      const user = userEvent.setup()
      vi.mocked(api.postSecret).mockRejectedValue(new ApiError(422, { input: { value: TOKEN } }))
      const logs = [vi.spyOn(console, 'error'), vi.spyOn(console, 'log')]
      renderAt('/')
      await pickTicketAndBudget(user)
      const input = screen.getByLabelText(/claude token/i)
      await user.type(input, TOKEN)
      await user.click(screen.getByRole('button', { name: /start run/i }))

      expect((await screen.findByRole('alert')).textContent).not.toContain(TOKEN)
      expect(JSON.stringify(logs.map((l) => l.mock.calls))).not.toContain(TOKEN)
      logs.forEach((l) => l.mockRestore())
      expect(input).toHaveValue('')
      expect(api.startRun).not.toHaveBeenCalled()
      expect(document.body.innerHTML).not.toContain(TOKEN)
    })

    it('does not store the token in localStorage, sessionStorage or the query cache', async () => {
      const user = userEvent.setup()
      const { queryClient } = renderAt('/')
      await pickTicketAndBudget(user)
      await user.type(screen.getByLabelText(/claude token/i), TOKEN)
      await user.click(screen.getByRole('button', { name: /start run/i }))
      await waitFor(() => expect(api.startRun).toHaveBeenCalled())

      expect(JSON.stringify(Object.entries(localStorage))).not.toContain(TOKEN)
      expect(JSON.stringify(Object.entries(sessionStorage))).not.toContain(TOKEN)
      const cached = JSON.stringify([
        queryClient
          .getQueryCache()
          .getAll()
          .map((q) => q.state),
        queryClient
          .getMutationCache()
          .getAll()
          .map((m) => [m.state.variables, m.state.error]),
      ])
      expect(cached).not.toContain(TOKEN)
    })

    it('rejects a value that does not start with sk-ant-oat before any request', async () => {
      const user = userEvent.setup()
      renderAt('/')
      await pickTicketAndBudget(user)
      await user.type(screen.getByLabelText(/claude token/i), 'sk-ant-api03-nope')
      await user.click(screen.getByRole('button', { name: /start run/i }))

      expect(await screen.findByRole('alert')).toHaveTextContent(/sk-ant-oat/)
      expect(screen.getByRole('alert')).not.toHaveTextContent('nope')
      expect(api.postSecret).not.toHaveBeenCalled()
      expect(api.startRun).not.toHaveBeenCalled()
    })

    it('does not silently start without a token when the field holds only spaces', async () => {
      const user = userEvent.setup()
      renderAt('/')
      await pickTicketAndBudget(user)
      await user.type(screen.getByLabelText(/claude token/i), '   ')
      await user.click(screen.getByRole('button', { name: /start run/i }))

      expect(await screen.findByRole('alert')).toHaveTextContent(/sk-ant-oat/)
      expect(api.startRun).not.toHaveBeenCalled()
    })

    it('starts without a token exactly as before', async () => {
      const user = userEvent.setup()
      renderAt('/')
      await pickTicketAndBudget(user)
      await user.click(screen.getByRole('button', { name: /start run/i }))

      await waitFor(() => expect(api.startRun).toHaveBeenCalledWith('HOOK-102', '200k'))
      expect(api.postSecret).not.toHaveBeenCalled()
    })
  })
})

describe('StartPage targets', () => {
  const several: TargetList = {
    default: 'sandbox',
    targets: [
      {
        id: 'sandbox',
        name: 'Sandbox',
        kind: 'sandbox',
        workdirs: ['.'],
        write: true,
      },
      {
        id: 'syntrix-code',
        name: 'Syntrix code',
        kind: 'real',
        workdirs: ['.', 'cmd', 'ui'],
        write: true,
      },
      {
        id: 'syntrix-deploy',
        name: 'Syntrix deploy',
        kind: 'real',
        workdirs: ['.'],
        write: false,
      },
    ],
  }

  beforeEach(() => {
    vi.mocked(api.tickets).mockResolvedValue(tickets)
    vi.mocked(api.targets).mockResolvedValue(several)
    vi.mocked(api.startRun).mockResolvedValue({ run_id: 'run-2-aaaaaaaa' })
    vi.mocked(api.run).mockResolvedValue(runView())
  })

  it('shows no repo choice when only the sandbox exists', async () => {
    vi.mocked(api.targets).mockResolvedValue(sandboxOnly)
    renderAt('/')

    await screen.findByRole('radio', { name: /HOOK-102/ })
    expect(screen.queryByLabelText('Repo')).not.toBeInTheDocument()
  })

  it('starts the run in the chosen repo and working directory', async () => {
    const user = userEvent.setup()
    renderAt('/')

    await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))
    await user.click(screen.getByRole('radio', { name: /200k/ }))
    await user.selectOptions(await screen.findByLabelText('Repo'), 'syntrix-code')
    await user.selectOptions(screen.getByLabelText('Working directory'), 'cmd')
    await user.click(screen.getByRole('button', { name: /start run/i }))

    await waitFor(() =>
      expect(api.startRun).toHaveBeenCalledWith('HOOK-102', '200k', {
        target: 'syntrix-code',
        workdir: 'cmd',
      }),
    )
  })

  it('goes back to the whole repo when the repo changes', async () => {
    const user = userEvent.setup()
    renderAt('/')

    await user.selectOptions(await screen.findByLabelText('Repo'), 'syntrix-code')
    await user.selectOptions(screen.getByLabelText('Working directory'), 'ui')
    await user.selectOptions(screen.getByLabelText('Repo'), 'sandbox')

    expect(screen.getByLabelText('Working directory')).toHaveValue('.')
  })

  it('does not let a read only repo be started', async () => {
    const user = userEvent.setup()
    renderAt('/')

    await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))
    await user.click(screen.getByRole('radio', { name: /200k/ }))
    await user.selectOptions(await screen.findByLabelText('Repo'), 'syntrix-deploy')

    expect(screen.getByRole('button', { name: /start run/i })).toBeDisabled()
    expect(screen.getByText(/cannot change this repo/i)).toBeInTheDocument()
  })

  describe('ticket view', () => {
    const views = {
      groups: ['backend', 'infra'],
      sprints: ['active', 'backlog'],
      default_group: null,
      default_sprint: 'active',
    }

    beforeEach(() => {
      sessionStorage.clear()
    })

    it('shows no selector when the tracker offers nothing to choose', async () => {
      renderAt('/')

      await screen.findByRole('radio', { name: /HOOK-102/ })
      expect(screen.queryByRole('group', { name: 'Ticket view' })).not.toBeInTheDocument()
    })

    it('offers the groups and sprints of the tracker and asks for the chosen view', async () => {
      vi.mocked(api.trackerViews).mockResolvedValue(views)
      const user = userEvent.setup()
      renderAt('/')

      const group = await screen.findByLabelText('Group')
      await user.selectOptions(group, 'infra')
      await user.selectOptions(screen.getByLabelText('Sprint'), 'backlog')

      await waitFor(() =>
        expect(api.tickets).toHaveBeenLastCalledWith({
          group: 'infra',
          sprint: 'backlog',
        }),
      )
      expect(JSON.parse(sessionStorage.getItem('sfct.ticketView') ?? '{}')).toEqual({
        group: 'infra',
        sprint: 'backlog',
      })
    })

    it('starts from the choice remembered for the session', async () => {
      sessionStorage.setItem('sfct.ticketView', JSON.stringify({ group: 'backend' }))
      vi.mocked(api.trackerViews).mockResolvedValue(views)
      renderAt('/')

      await waitFor(() => expect(api.tickets).toHaveBeenCalledWith({ group: 'backend' }))
      expect(await screen.findByLabelText('Group')).toHaveValue('backend')
    })

    it('says how old the list is and reads past the cache on Refresh', async () => {
      const readAt = new Date(Date.now() - 5 * 60_000).toISOString()
      vi.mocked(api.tickets).mockResolvedValue(
        tickets.map((t) => ({ ...t, read_at: readAt, cached: true })),
      )
      const user = userEvent.setup()
      renderAt('/')

      expect(await screen.findByText(/2 tickets · read 5 min ago \(cached\)/)).toBeInTheDocument()
      await user.click(screen.getByRole('button', { name: 'Refresh' }))

      await waitFor(() => expect(api.tickets).toHaveBeenLastCalledWith({}, true))
    })

    it('asks before it cleans the whole cache, and only then clears it', async () => {
      const user = userEvent.setup()
      renderAt('/')

      await screen.findByRole('radio', { name: /HOOK-102/ })
      await user.click(screen.getByRole('button', { name: 'Clean all' }))
      expect(api.evictTickets).not.toHaveBeenCalled()
      await user.click(screen.getByRole('button', { name: 'Cancel' }))
      expect(api.evictTickets).not.toHaveBeenCalled()

      await user.click(screen.getByRole('button', { name: 'Clean all' }))
      await user.click(screen.getByRole('button', { name: 'Yes, clean all' }))

      await waitFor(() => expect(api.evictTickets).toHaveBeenCalledWith(undefined))
      await waitFor(() => expect(vi.mocked(api.tickets).mock.calls.length).toBeGreaterThan(1))
    })

    it('says so, and flags each ticket, when the list is the last answer because the tracker is down', async () => {
      const readAt = new Date(Date.now() - 5 * 60_000).toISOString()
      vi.mocked(api.tickets).mockResolvedValue(
        tickets.map((t) => ({
          ...t,
          read_at: readAt,
          cached: true,
          stale: true,
        })),
      )
      renderAt('/')

      expect(await screen.findByRole('status')).toHaveTextContent(/tracker could not be reached/i)
      expect(screen.getAllByText('cache only')).toHaveLength(2)
    })

    it('shows why a ticket cannot start, and does not let it be picked', async () => {
      // Task goal: a GitHub issue by someone who is not the owner, a member or a collaborator is refused with a reason.
      const reason =
        'Opened by drive-by-dev, who is not the repository owner, a member or a collaborator, so the agent will not take its text as a prompt.'
      vi.mocked(api.tickets).mockResolvedValue([
        tickets[0],
        { ...tickets[1], start_refusal: reason },
      ])
      const user = userEvent.setup()
      renderAt('/')

      const refused = await screen.findByRole('radio', { name: /BILL-203/ })
      expect(refused).toBeDisabled()
      expect(screen.getByText(reason)).toBeInTheDocument()
      expect(screen.getByText('Refused')).toBeInTheDocument()
      await user.click(refused)
      expect(refused).not.toBeChecked()
      expect(screen.getByRole('radio', { name: /HOOK-102/ })).toBeEnabled()
    })

    it('shows the reason the server gave when it refuses a start', async () => {
      const reason = 'Opened by drive-by-dev, who is not the repository owner.'
      vi.mocked(api.startRun).mockRejectedValue(
        new ApiError(403, { error: 'ticket_refused', message: reason }),
      )
      const user = userEvent.setup()
      renderAt('/')

      await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))
      await user.click(screen.getByRole('radio', { name: /200k/ }))
      await user.click(screen.getByRole('button', { name: /^Start/ }))

      expect(await screen.findByText(new RegExp(reason))).toBeInTheDocument()
    })

    it('shows no stale note for a plain cache hit', async () => {
      vi.mocked(api.tickets).mockResolvedValue(
        tickets.map((t) => ({
          ...t,
          read_at: new Date().toISOString(),
          cached: true,
        })),
      )
      renderAt('/')

      await screen.findByRole('radio', { name: /HOOK-102/ })
      expect(screen.queryByText('cache only')).not.toBeInTheDocument()
    })

    it('warns before Start that a cache-only ticket might already have been executed, and still allows it', async () => {
      vi.mocked(api.tickets).mockResolvedValue(
        tickets.map((t) => ({
          ...t,
          read_at: new Date().toISOString(),
          cached: true,
          stale: true,
        })),
      )
      const user = userEvent.setup()
      renderAt('/')

      await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))

      expect(screen.getByRole('alert', { name: 'Start warning' })).toHaveTextContent(
        /not confirmed by the tracker.*might already have been executed/i,
      )
      await user.click(screen.getByRole('radio', { name: /200k/ }))
      expect(screen.getByRole('button', { name: 'Start run' })).toBeEnabled()
    })

    it('marks a ticket that was run before and warns, with a link to the latest run, when it is picked', async () => {
      vi.mocked(api.runs).mockResolvedValue([
        openRun('HOOK-102', 'COMPLETED', { updated_at: '2026-11-01T10:00:00Z' }),
        openRun('HOOK-102', 'COMPLETED', { run_id: 'run-new', updated_at: '2026-11-02T10:00:00Z' }),
      ])
      const user = userEvent.setup()
      renderAt('/')

      const row = await screen.findByRole('radio', { name: /HOOK-102/ })
      expect(within(row.closest('label')!).getByText('run before')).toBeInTheDocument()
      expect(screen.queryByRole('alert', { name: 'Start warning' })).not.toBeInTheDocument()
      await user.click(row)

      const warning = screen.getByRole('alert', { name: 'Start warning' })
      expect(warning).toHaveTextContent(/already run 2 times/i)
      expect(within(warning).getByRole('link', { name: 'Latest run' })).toHaveAttribute(
        'href',
        '/runs/run-new',
      )
      await user.click(screen.getByRole('radio', { name: /200k/ }))
      expect(screen.getByRole('button', { name: 'Start run' })).toBeEnabled()
    })

    it('shows no mark or warning for a live ticket that was never run', async () => {
      const user = userEvent.setup()
      renderAt('/')

      await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))

      expect(screen.queryByText('run before')).not.toBeInTheDocument()
      expect(screen.queryByRole('alert', { name: 'Start warning' })).not.toBeInTheDocument()
    })

    it('puts the group first and marks the sprint as the secondary choice', async () => {
      vi.mocked(api.trackerViews).mockResolvedValue(views)
      renderAt('/')

      const group = await screen.findByLabelText('Group')
      const sprint = screen.getByLabelText('Sprint')
      expect(group.compareDocumentPosition(sprint) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
      expect(screen.getByText('(optional)')).toBeInTheDocument()
    })

    it('shows the first tickets and counts the rest', async () => {
      vi.mocked(api.tickets).mockResolvedValue(
        Array.from({ length: 45 }, (_, i) => ({
          ...tickets[0],
          id: `T-${i}`,
          key: `T-${i}`,
        })),
      )
      renderAt('/')

      expect(await screen.findByText(/5 more not shown/)).toBeInTheDocument()
      expect(screen.getAllByRole('radio', { name: /^T-/ })).toHaveLength(40)
    })
  })
})

describe('StartPage pipelines', () => {
  const offered = (pipelines: { id: string; name: string }[]): TargetList => ({
    ...sandboxOnly,
    pipelines,
    default_pipeline: 'default',
  })

  beforeEach(() => {
    vi.mocked(api.tickets).mockResolvedValue(tickets)
    vi.mocked(api.startRun).mockResolvedValue({ run_id: 'run-2-aaaaaaaa' })
    vi.mocked(api.run).mockResolvedValue(runView())
  })

  it('shows no pipeline choice when only one pipeline exists', async () => {
    vi.mocked(api.targets).mockResolvedValue(offered([{ id: 'default', name: 'Default' }]))
    renderAt('/')

    await screen.findByRole('radio', { name: /HOOK-102/ })
    expect(screen.queryByLabelText('Pipeline')).not.toBeInTheDocument()
  })

  it('starts with the default pipeline untouched and sends none', async () => {
    vi.mocked(api.targets).mockResolvedValue(
      offered([
        { id: 'default', name: 'Default' },
        { id: 'shaped', name: 'Shaped' },
      ]),
    )
    const user = userEvent.setup()
    renderAt('/')

    await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))
    await user.click(screen.getByRole('radio', { name: /200k/ }))
    expect(await screen.findByLabelText('Pipeline')).toHaveValue('default')
    await user.click(screen.getByRole('button', { name: /start run/i }))

    await waitFor(() => expect(api.startRun).toHaveBeenCalledWith('HOOK-102', '200k'))
  })

  it('starts the run with the chosen pipeline', async () => {
    vi.mocked(api.targets).mockResolvedValue(
      offered([
        { id: 'default', name: 'Default' },
        { id: 'shaped', name: 'Shaped' },
      ]),
    )
    const user = userEvent.setup()
    renderAt('/')

    await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))
    await user.click(screen.getByRole('radio', { name: /200k/ }))
    await user.selectOptions(await screen.findByLabelText('Pipeline'), 'shaped')
    await user.click(screen.getByRole('button', { name: /start run/i }))

    await waitFor(() =>
      expect(api.startRun).toHaveBeenCalledWith('HOOK-102', '200k', {
        pipeline: 'shaped',
      }),
    )
  })

  it('preselects the repo default pipeline and sends none until the person changes it', async () => {
    vi.mocked(api.targets).mockResolvedValue({
      default: 'sandbox',
      targets: [
        {
          id: 'sandbox',
          name: 'Sandbox',
          kind: 'sandbox',
          workdirs: ['.'],
          write: true,
          pipeline: 'shaped',
        },
        {
          id: 'other',
          name: 'Other',
          kind: 'real',
          workdirs: ['.'],
          write: true,
        },
      ],
      pipelines: [
        { id: 'default', name: 'Default' },
        { id: 'shaped', name: 'Shaped' },
      ],
      default_pipeline: 'default',
    })
    const user = userEvent.setup()
    renderAt('/')

    expect(await screen.findByLabelText('Pipeline')).toHaveValue('shaped')
    await user.selectOptions(screen.getByLabelText('Repo'), 'other')
    expect(screen.getByLabelText('Pipeline')).toHaveValue('default')
  })
})

// Interactive speccing, piece 4: the template and auto mode are chosen at Start for a pipeline that shapes.
describe('StartPage speccing choices', () => {
  const shaping: TargetList = {
    ...sandboxOnly,
    pipelines: [
      { id: 'default', name: 'Default', shapes: false, spec_template: 'decision-cards' },
      { id: 'shaped', name: 'Shaped', shapes: true, spec_template: 'decision-cards' },
    ],
    default_pipeline: 'shaped',
    spec_templates: [
      { id: 'decision-cards', name: 'Decision cards' },
      { id: 'superpowers', name: 'Superpowers spec' },
    ],
  }

  beforeEach(() => {
    vi.mocked(api.tickets).mockResolvedValue(tickets)
    vi.mocked(api.targets).mockResolvedValue(shaping)
    vi.mocked(api.startRun).mockResolvedValue({ run_id: 'run-2-aaaaaaaa' })
    vi.mocked(api.run).mockResolvedValue(runView())
  })

  it('offers the templates with the pipeline default selected, and sends none until it changes', async () => {
    const user = userEvent.setup()
    renderAt('/')

    await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))
    await user.click(screen.getByRole('radio', { name: /200k/ }))
    expect(await screen.findByLabelText('Spec template')).toHaveValue('decision-cards')
    await user.click(screen.getByRole('button', { name: /start run/i }))

    await waitFor(() => expect(api.startRun).toHaveBeenCalledWith('HOOK-102', '200k'))
  })

  it('starts with the superpowers template and auto mode when the person picks them', async () => {
    const user = userEvent.setup()
    renderAt('/')

    await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))
    await user.click(screen.getByRole('radio', { name: /200k/ }))
    await user.selectOptions(await screen.findByLabelText('Spec template'), 'superpowers')
    await user.click(screen.getByRole('checkbox', { name: /auto mode/i }))
    await user.click(screen.getByRole('button', { name: /start run/i }))

    await waitFor(() =>
      expect(api.startRun).toHaveBeenCalledWith('HOOK-102', '200k', {
        specTemplate: 'superpowers',
        autoSpec: true,
      }),
    )
  })

  it('shows neither choice for a pipeline with no shaping phase', async () => {
    vi.mocked(api.targets).mockResolvedValue({ ...shaping, default_pipeline: 'default' })
    renderAt('/')

    await screen.findByRole('radio', { name: /HOOK-102/ })
    expect(screen.queryByLabelText('Spec template')).not.toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: /auto mode/i })).not.toBeInTheDocument()
  })
})
