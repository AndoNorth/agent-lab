import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vite-plus/test'
import { breakdown } from '@/lib/breakdown'
import type { ResourcePeak, RunMetrics, RunView } from '@/lib/types'
import metricsAnswer from '@/test/captured/run-metrics-completed.json'
import viewSteps from '@/test/captured/run-view-steps-completed.json'
import { runView } from '@/test/fixtures'
import { BreakdownPanel } from './BreakdownPanel'

// Both files were captured from run-2-6f163494 on the isolated mock stack: the run view's rows
// (`GET /webhook/run`) and the run-metrics answer (`GET /webhook/run-metrics`) of the same completed run.
const metrics = metricsAnswer as unknown as RunMetrics
const view = runView({ steps: viewSteps.steps as RunView['steps'] })

const shares = (source: RunView | RunMetrics) => {
  const b = breakdown(source.steps)!
  return [b.time, b.tokens, b.cost].map((bar) => bar?.segments.map((s) => [s.step, s.share]))
}

describe('BreakdownPanel', () => {
  it("draws the same shares from an ended run's metrics answer as from its step rows", () => {
    expect(shares(metrics)).toEqual(shares(view))
    expect(breakdown(metrics.steps)!.time.largest?.step).toBe('approve_plan')
  })

  it("names the largest step of the seeded run's time and tokens", () => {
    render(<BreakdownPanel source={metrics} />)

    expect(screen.getByTestId('breakdown-time-largest')).toHaveTextContent(
      'Approve plan took 34% of the time',
    )
    expect(screen.getByTestId('breakdown-tokens-largest')).toHaveTextContent(
      'Plan took 100% of the tokens',
    )
  })

  it("puts the waiting steps apart, and their time is the header's waited time", () => {
    render(<BreakdownPanel source={view} />)

    // approve_plan 2825 + 1210 and review_mr 2325 ms
    expect(screen.getByTestId('breakdown-time-waiting')).toHaveTextContent(
      'Hatched: waited on a person 6.4s',
    )
  })

  it('shows cost as missing when no step recorded one, and a partial value as missing', () => {
    const { unmount } = render(<BreakdownPanel source={metrics} />)
    expect(screen.getByTestId('breakdown-cost-missing')).toBeInTheDocument()
    unmount()

    const partial: RunMetrics = {
      ...metrics,
      tokens: { ...metrics.tokens, partial: true },
    }
    render(<BreakdownPanel source={partial} />)
    expect(screen.getByTestId('breakdown-tokens-missing')).toBeInTheDocument()
    expect(screen.queryByTestId('breakdown-tokens-bar')).not.toBeInTheDocument()
  })

  // The shape of `resource_peak` as the wrapper answers it for a run with two sampled scopes in one slot (#293).
  const peak: ResourcePeak = {
    cpu_pct: { value: 50, unit: 'percent', better: 'down', source: 'sampler', partial: false },
    mem_bytes: {
      value: 4 * 1024 ** 3,
      unit: 'bytes',
      better: 'down',
      source: 'sampler',
      partial: false,
    },
    methods: ['scope', 'workdir'],
  }

  it("shows the run's CPU and memory peak and how it was sampled", () => {
    render(<BreakdownPanel source={{ ...metrics, resource_peak: peak }} />)

    expect(screen.getByTestId('breakdown-peak')).toHaveTextContent('50.0% CPU, 4.0 GiB')
    expect(screen.getByTestId('breakdown-peak')).toHaveTextContent('Sampled by scope, workdir')
  })

  it('takes the peak of a run view from the caller, and shows it', () => {
    render(<BreakdownPanel source={view} peak={peak} />)

    expect(screen.getByTestId('breakdown-peak')).toHaveTextContent('50.0% CPU, 4.0 GiB')
  })

  it('shows no peak when it is null, partial or absent', () => {
    const partial = { ...peak, cpu_pct: { ...peak.cpu_pct, partial: true } }
    const { rerender } = render(<BreakdownPanel source={{ ...metrics, resource_peak: null }} />)
    expect(screen.queryByTestId('breakdown-peak')).not.toBeInTheDocument()
    rerender(<BreakdownPanel source={{ ...metrics, resource_peak: partial }} />)
    expect(screen.queryByTestId('breakdown-peak')).not.toBeInTheDocument()
    rerender(<BreakdownPanel source={view} />)
    expect(screen.queryByTestId('breakdown-peak')).not.toBeInTheDocument()
  })

  it('draws no panel for a run with no timing yet', () => {
    const { container } = render(
      <BreakdownPanel source={runView({ steps: [{ ...view.steps[0], duration_ms: null }] })} />,
    )
    expect(container).toBeEmptyDOMElement()
  })
})
