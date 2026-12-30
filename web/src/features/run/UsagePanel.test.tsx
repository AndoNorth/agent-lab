import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vite-plus/test'
import { runView, stepRow } from '@/test/fixtures'
import { UsagePanel } from './UsagePanel'

const view = runView({
  budget: {
    preset: '200k',
    total_tokens: 200_000,
    spent_tokens: 12_300,
    cost_usd: 0.0431,
    phases: {
      plan: { allowance: 20_000, spent: 10_000 },
      implement: { allowance: 180_000, spent: 2_300 },
    },
  },
  steps: [
    stepRow({ step: 'fetch_ticket' }),
    stepRow({
      step: 'shape',
      tokens: 7_000,
      cost_usd: 0.01,
      duration_ms: 12_000,
      detail: {
        model: 'haiku',
        input_tokens: 1_000,
        output_tokens: 500,
        cache_read_tokens: 5_000,
        cache_creation_tokens: 500,
        turns: 9,
        tool_calls: 8,
        job_id: 'j1',
      },
    }),
    stepRow({
      step: 'shape',
      iteration: 2,
      tokens: 3_000,
      cost_usd: 0.0131,
      duration_ms: 8_000,
      detail: {
        model: 'sonnet',
        input_tokens: 2_000,
        output_tokens: 1_000,
        turns: 3,
        tool_calls: 2,
      },
    }),
    stepRow({
      step: 'implement',
      tokens: 2_300,
      cost_usd: 0.02,
      duration_ms: 4_000,
      detail: { model: 'sonnet', input_tokens: 1_800, output_tokens: 500 },
    }),
  ],
})

const cells = (row: HTMLElement) =>
  within(row)
    .getAllByRole('cell')
    .map((c) => c.textContent)

describe('UsagePanel', () => {
  it('lists one line per model-backed step attempt with its token types, cost and time', () => {
    render(<UsagePanel view={view} />)
    const rows = within(screen.getByRole('table', { name: 'Usage by step' })).getAllByRole('row')
    // header, three attempts, total
    expect(rows).toHaveLength(5)
    expect(cells(rows[1])).toEqual([
      'Shape',
      'haiku',
      '9',
      '8',
      '1,000',
      '500',
      '5,000',
      '500',
      '$0.0100',
      '12.0s',
    ])
    expect(cells(rows[2])[0]).toBe('Shape #2')
  })

  it('totals the run and shows the budget it counts against', () => {
    render(<UsagePanel view={view} />)
    const rows = within(screen.getByRole('table', { name: 'Usage by step' })).getAllByRole('row')
    expect(cells(rows[4])).toEqual([
      'Total',
      '',
      '12',
      '10',
      '4,800',
      '2,000',
      '5,000',
      '500',
      '$0.0431',
      '',
    ])
    expect(screen.getByText('12,300 of 200,000 tokens')).toBeInTheDocument()
  })

  it('splits the run by model, summing tokens and pricing each model on its own', () => {
    render(<UsagePanel view={view} />)
    const items = within(screen.getByRole('list', { name: 'Usage by model' }))
      .getAllByRole('listitem')
      .map((i) => i.textContent)
    expect(items).toEqual(['haiku - 7,000 tokens - $0.0100', 'sonnet - 5,300 tokens - $0.0331'])
  })

  // Cache reads count a tenth against the budget, so the counted total is less than the columns add up to.
  it('says how cache reads count when the budget counts them at a fraction', () => {
    const counting = (cache_reads_per_token?: number) =>
      runView({ ...view, budget: { ...view.budget, cache_reads_per_token } })

    const { unmount } = render(<UsagePanel view={counting(10)} />)
    expect(
      screen.getByText('Cache reads count 1 token in 10 against the budget.'),
    ).toBeInTheDocument()
    unmount()

    render(<UsagePanel view={counting(undefined)} />)
    expect(screen.queryByText(/Cache reads count/)).not.toBeInTheDocument()
  })

  it('renders nothing before a model-backed step has run', () => {
    const { container } = render(
      <UsagePanel view={runView({ steps: [stepRow({ step: 'fetch_ticket' })] })} />,
    )
    expect(container).toBeEmptyDOMElement()
  })
})
