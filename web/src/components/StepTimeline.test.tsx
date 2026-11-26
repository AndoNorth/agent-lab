import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vite-plus/test'
import { stepRow } from '@/test/fixtures'
import { formatDuration } from '@/lib/format'
import { StepTimeline } from './StepTimeline'

describe('formatDuration', () => {
  it.each([
    [null, ''],
    [450, '450ms'],
    [2100, '2.1s'],
    [14000, '14.0s'],
  ])('%s is %s', (ms, expected) => {
    expect(formatDuration(ms)).toBe(expected)
  })
})

describe('StepTimeline', () => {
  it('lists steps with readable names and durations', () => {
    render(
      <StepTimeline
        steps={[
          stepRow({ step: 'fetch_ticket', duration_ms: 2100 }),
          stepRow({ step: 'open_mr', status: 'running', duration_ms: null }),
        ]}
        current="open_mr"
      />,
    )

    const items = within(screen.getByRole('list', { name: 'Steps' })).getAllByRole('listitem')
    expect(items).toHaveLength(2)
    expect(items[0]).toHaveTextContent('Fetch ticket')
    expect(items[0]).toHaveTextContent('2.1s')
    expect(items[1]).toHaveTextContent('Open MR')
  })

  it('marks the running step as current', () => {
    render(
      <StepTimeline
        steps={[stepRow({ step: 'plan', status: 'running', duration_ms: null })]}
        current="plan"
      />,
    )

    expect(screen.getByRole('listitem')).toHaveAttribute('aria-current', 'step')
  })

  it('shows retries and a repeated iteration', () => {
    render(
      <StepTimeline
        steps={[stepRow({ step: 'plan', iteration: 2, attempts: 3 })]}
        current={null}
      />,
    )

    expect(screen.getByRole('listitem')).toHaveTextContent('Plan #2')
    expect(screen.getByRole('listitem')).toHaveTextContent('2 retries')
  })

  it('shows the error of a failed step', () => {
    render(
      <StepTimeline
        steps={[stepRow({ status: 'failed', last_error: 'Issue does not exist' })]}
        current={null}
      />,
    )

    expect(screen.getByRole('listitem')).toHaveTextContent('Issue does not exist')
  })

  it('shows the answers that caused a re-plan, and the question gate as a step', () => {
    render(
      <StepTimeline
        steps={[
          stepRow({ step: 'answer', status: 'waiting', duration_ms: null }),
          stepRow({
            step: 'plan',
            iteration: 2,
            answers: [{ question: 'Which step?', answer: 'the payment' }],
          }),
        ]}
        current="answer"
      />,
    )

    const items = screen.getAllByRole('listitem')
    expect(items[0]).toHaveTextContent('Answer')
    expect(items[0]).toHaveAttribute('aria-current', 'step')
    expect(items[1]).toHaveTextContent('Plan #2')
    expect(items[1]).toHaveTextContent('“the payment”')
  })

  it('marks a gate that is waiting for a person as current', () => {
    render(
      <StepTimeline
        steps={[stepRow({ step: 'approve_plan', status: 'waiting', duration_ms: null })]}
        current="approve_plan"
      />,
    )

    const item = screen.getByRole('listitem')
    expect(item).toHaveAttribute('aria-current', 'step')
    expect(item).toHaveTextContent('Approve plan')
  })

  it('quotes the feedback that caused a new iteration', () => {
    render(
      <StepTimeline
        steps={[stepRow({ step: 'plan', iteration: 2, feedback: 'Too vague' })]}
        current={null}
      />,
    )

    expect(screen.getByRole('listitem')).toHaveTextContent('Plan #2')
    expect(screen.getByRole('listitem')).toHaveTextContent('“Too vague”')
  })

  it('shows the model, tokens, turns and tool calls of an agent step', () => {
    render(
      <StepTimeline
        steps={[
          stepRow({
            step: 'implement',
            tokens: 54_000,
            detail: { model: 'ollama/gemma4:latest', turns: 1, tool_calls: 1, job_id: 'j' },
          }),
        ]}
        current={null}
      />,
    )

    expect(screen.getByRole('listitem')).toHaveTextContent(
      'ollama/gemma4:latest · 54,000 tokens · 1 turn · 1 tool call',
    )
  })

  it('shows the model of a plan step that has no turns', () => {
    render(
      <StepTimeline
        steps={[stepRow({ step: 'plan', tokens: 900, detail: { model: 'ollama/gemma4:latest' } })]}
        current={null}
      />,
    )

    expect(screen.getByRole('listitem')).toHaveTextContent('ollama/gemma4:latest · 900 tokens')
    expect(screen.getByRole('listitem')).not.toHaveTextContent('turn')
  })

  it('shows what CI said and how many fix attempts the watch has used', () => {
    render(
      <StepTimeline
        steps={[stepRow({ step: 'watch_ci', detail: { ci: 'failing', fix_attempts: 1 } })]}
        current={null}
      />,
    )

    expect(screen.getByRole('listitem')).toHaveTextContent('Watch CI')
    expect(screen.getByRole('listitem')).toHaveTextContent('CI failing · 1 CI fix attempt')
  })

  it('shows the reasoning effort beside the model when the step ran with one', () => {
    render(
      <StepTimeline
        steps={[
          stepRow({
            step: 'implement',
            tokens: 900,
            detail: { model: 'claude-sonnet-5-5', effort: 'high' },
          }),
        ]}
        current={null}
      />,
    )

    expect(screen.getByRole('listitem')).toHaveTextContent('claude-sonnet-5-5 (high) · 900 tokens')
  })

  it('shows a step that stopped at the budget gate in the budget colour, not as a failure', () => {
    const steps = [
      stepRow({ step: 'plan' }),
      stepRow({ step: 'implement', status: 'failed', last_error: 'Stopped: budget exhausted' }),
    ]
    const { rerender } = render(<StepTimeline steps={steps} current="implement" budgetStopped />)

    expect(screen.getByText('Stopped: budget exhausted')).toHaveClass('text-s-budget')

    rerender(<StepTimeline steps={steps} current="implement" />)
    expect(screen.getByText('Stopped: budget exhausted')).toHaveClass('text-s-fail')
  })

  it('shows a skipped step as skipped, with the reason, and not as done or failed', () => {
    render(
      <StepTimeline
        steps={[
          stepRow({ step: 'review_mr' }),
          stepRow({
            step: 'comment',
            status: 'skipped',
            detail: { skipped: 'the JIRA tracker is read-only' },
          }),
        ]}
        current={null}
      />,
    )

    const row = screen.getAllByRole('listitem')[1]
    expect(row).toHaveTextContent('Skipped: the JIRA tracker is read-only')
    expect(row.querySelector('svg')).toHaveClass('text-muted-foreground')
  })
})
