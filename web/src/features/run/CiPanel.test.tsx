import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vite-plus/test'
import { stepRow } from '@/test/fixtures'
import { CiPanel } from './CiPanel'

describe('CiPanel', () => {
  it('shows nothing before the watch step has looked', () => {
    const { container } = render(<CiPanel steps={[stepRow({ step: 'open_mr' })]} />)
    expect(container).toBeEmptyDOMElement()
  })

  it('shows the verdict, each check, the pipeline link and the fix attempts of the last look', () => {
    const steps = [
      stepRow({ step: 'watch_ci', iteration: 1, detail: { ci: 'failing', fix_attempts: 0 } }),
      stepRow({
        step: 'watch_ci',
        iteration: 2,
        detail: {
          ci: 'failing',
          fix_attempts: 1,
          pipeline_url: 'https://github.com/acme/sandbox/runs/9000',
          checks: [
            { name: 'build', state: 'failing' },
            { name: 'lint', state: 'passing' },
          ],
        },
      }),
    ]
    render(<CiPanel steps={steps} />)

    expect(screen.getByText(/Checks failing/)).toHaveTextContent('1 fix attempt used')
    expect(screen.getByRole('link', { name: 'Open the pipeline' })).toHaveAttribute(
      'href',
      'https://github.com/acme/sandbox/runs/9000',
    )
    const items = screen.getAllByRole('listitem').map((li) => li.textContent)
    expect(items).toEqual(['buildfailing', 'lintpassing'])
  })

  it('does not link a pipeline url that is not http', () => {
    const detail = { ci: 'passing', pipeline_url: 'javascript:alert(1)' }
    render(<CiPanel steps={[stepRow({ step: 'watch_ci', detail })]} />)
    expect(screen.queryByRole('link')).toBeNull()
    expect(screen.getByText('Checks passing')).toBeInTheDocument()
  })

  it('says when there is no CI or it never finished', () => {
    const { rerender } = render(
      <CiPanel steps={[stepRow({ step: 'watch_ci', detail: { ci: 'none' } })]} />,
    )
    expect(screen.getByText('No CI on this merge request')).toBeInTheDocument()
    rerender(<CiPanel steps={[stepRow({ step: 'watch_ci', detail: { ci: 'timeout' } })]} />)
    expect(screen.getByText('CI did not finish in time')).toBeInTheDocument()
  })
})
