import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { api } from '@/lib/api'
import type {
  Metric,
  MetricsCost,
  MetricsFlow,
  MetricsResources,
  MetricsSummary,
} from '@/lib/types'
import { restoreDefaults } from '@/test/mockApi'
import { renderAt } from '@/test/render'

vi.mock('@/lib/api', async (importActual) => {
  const actual = await importActual<typeof import('@/lib/api')>()
  const { apiMock } = await import('@/test/mockApi')
  return { ...actual, api: apiMock() }
})

const m = (value: number | null, partial = false, unit = 'count'): Metric => ({
  value,
  unit,
  better: 'neither',
  source: 'run_json',
  partial,
})

const summary = (window: string): MetricsSummary => ({
  window,
  flow: {
    runs_in_flight: { ...m(5), window },
    first_pass_success: { ...m(0.5, true, 'share'), window },
    send_backs_per_run: { ...m(0.5), window },
  },
  cost: {
    tokens: { ...m(1000), window },
    cost_usd: { ...m(1.5), window },
    cost_per_run: { ...m(0.5), window },
  },
})

const flow = (window: string): MetricsFlow => ({
  window,
  runs: m(4),
  runs_in_flight: {
    running: m(2),
    waiting_on_you: m(2),
    in_review: m(1),
    unknown: m(0),
    total: m(5),
  },
  first_pass_success: m(0.5, true, 'share'),
  send_backs: { total: m(2), per_run: m(0.5) },
  gate_waits: [
    { step: 'approve_plan', rows: 4, p50_ms: m(60_000), p90_ms: m(600_000) },
    { step: 'review_mr', rows: 3, p50_ms: m(30_000), p90_ms: m(45_000) },
  ],
})

const cost = (window: string, perPr: number | null): MetricsCost => ({
  window,
  cost_usd: m(1.5),
  cost_per_run: m(0.5),
  cost_per_merged_pr: { ...m(perPr, perPr === null), merged_prs: perPr === null ? 0 : 3 },
})

const online = (window: string): MetricsResources => ({
  window,
  sampler: 'online',
  last_report_at: '2027-01-02T10:00:00Z',
  factory: { cpu_share: m(0.25, false, 'share'), memory_share: m(0.5, false, 'share') },
  claude_share: { ...m(0.75, false, 'share'), factory_tokens: 300, other_tokens: 100 },
})

const offline = (window: string): MetricsResources => ({
  window,
  sampler: 'offline',
  last_report_at: null,
  factory: { cpu_share: m(null, true, 'share'), memory_share: m(null, true, 'share') },
  claude_share: { ...m(null, true, 'share'), factory_tokens: 0, other_tokens: 0 },
})

function serve(resources: (w: string) => MetricsResources, perPr: number | null = 0.6) {
  vi.mocked(api.metrics).mockImplementation((async (group: string, window: string) => {
    if (group === 'summary') return summary(window)
    if (group === 'flow') return flow(window)
    if (group === 'cost') return cost(window, perPr)
    return resources(window)
  }) as never)
}

beforeEach(() => {
  vi.resetAllMocks()
  restoreDefaults(api as never)
})

describe('the flow strip on the board', () => {
  it('shows the four tiles, each linking to /resources (issue #215)', async () => {
    serve(online)
    renderAt('/board')

    const strip = await screen.findByRole('navigation', { name: 'Flow strip' })
    expect(await within(strip).findByText('5')).toBeInTheDocument()
    expect(within(strip).getByText('2 running, 2 waiting on you, 1 in review')).toBeInTheDocument()
    expect(within(strip).getByText('50%')).toBeInTheDocument()
    expect(within(strip).getByText('25% CPU, 50% memory')).toBeInTheDocument()
    expect(within(strip).getByText('75%')).toBeInTheDocument()
    const links = within(strip).getAllByRole('link')
    expect(links).toHaveLength(4)
    links.forEach((l) => expect(l).toHaveAttribute('href', '/resources'))
  })

  it('says the host has not reported on the two share tiles and keeps the flow tiles while the sampler is offline', async () => {
    serve(offline)
    renderAt('/board')

    const strip = await screen.findByRole('navigation', { name: 'Flow strip' })
    expect(await within(strip).findAllByText('The host has not reported')).toHaveLength(2)
    expect(within(strip).getByText('2 running, 2 waiting on you, 1 in review')).toBeInTheDocument()
    expect(within(strip).getByText('50%')).toBeInTheDocument()
    expect(within(strip).queryByText(/^0%$| CPU, /)).toBeNull()
  })
})

describe('the resources page', () => {
  it('is reached from the Resources header item and reads the window the selector names', async () => {
    serve(online)
    renderAt('/board')

    await userEvent.click(screen.getByRole('link', { name: 'Resources' }))
    const select = await screen.findByRole('combobox', { name: 'Window' })
    expect(
      within(select)
        .getAllByRole('option')
        .map((o) => o.textContent),
    ).toEqual(['1 hour', '24 hours', '7 days', '30 days', '90 days'])

    await userEvent.selectOptions(select, '7d')

    expect(api.metrics).toHaveBeenCalledWith('flow', '7d')
    expect(api.metrics).toHaveBeenCalledWith('cost', '7d')
  })

  it('draws the flow tiles with cost per merged PR and a bar for each gate with its median and 90th percentile', async () => {
    serve(online)
    renderAt('/resources')

    const flowBlock = await screen.findByRole('region', { name: 'Flow' })
    expect(await within(flowBlock).findByText('$0.60')).toBeInTheDocument()
    expect(within(flowBlock).getByText('3 merged')).toBeInTheDocument()
    const gate = await screen.findByText('Approve plan')
    expect(gate.closest('li')).toHaveTextContent('median 1 min, 90th percentile 10 min')
    expect(screen.getByText('Review MR').closest('li')).toHaveTextContent(
      'median 30s, 90th percentile 45s',
    )
  })

  it('shows a note, never zero, for a cost per merged PR with no merged run', async () => {
    serve(online, null)
    renderAt('/resources')

    const flowBlock = await screen.findByRole('region', { name: 'Flow' })
    expect(await within(flowBlock).findByText('No run merged in the window')).toBeInTheDocument()
    expect(within(flowBlock).queryByText('$0.00')).toBeNull()
  })
})
