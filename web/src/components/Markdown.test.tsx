import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vite-plus/test'
import { Markdown } from './Markdown'

describe('Markdown', () => {
  it('renders headings, lists and code', () => {
    render(<Markdown>{'## Findings\n\n- one\n- two\n\n`a.py:1`'}</Markdown>)

    expect(screen.getByRole('heading', { name: 'Findings' })).toBeInTheDocument()
    expect(screen.getAllByRole('listitem')).toHaveLength(2)
    expect(screen.getByText('a.py:1').tagName).toBe('CODE')
  })

  it('never renders raw html', () => {
    const { container } = render(
      <Markdown>{'hello <script>alert(1)</script> <b>bold</b>'}</Markdown>,
    )

    expect(container.querySelector('script')).toBeNull()
    expect(container.querySelector('b')).toBeNull()
  })

  it('drops images, since an address in model output would be fetched when the page is read', () => {
    const { container } = render(<Markdown>{'![x](https://evil.test/p.png)'}</Markdown>)

    expect(container.querySelector('img')).toBeNull()
  })

  it('links only http and https, in a new tab', () => {
    render(<Markdown>{'[ok](https://example.test/a) and [bad](javascript:alert(1))'}</Markdown>)

    const link = screen.getByRole('link', { name: 'ok' })
    expect(link).toHaveAttribute('href', 'https://example.test/a')
    expect(link).toHaveAttribute('target', '_blank')
    expect(link).toHaveAttribute('rel', 'noreferrer')
    expect(screen.queryByRole('link', { name: 'bad' })).toBeNull()
  })

  it('renders a GFM table as a table', () => {
    render(<Markdown>{'| File | Change |\n|---|---|\n| a.py | edit |'}</Markdown>)

    expect(screen.getByRole('table')).toBeInTheDocument()
    expect(screen.getByRole('columnheader', { name: 'File' })).toBeInTheDocument()
    expect(screen.getByRole('cell', { name: 'a.py' })).toBeInTheDocument()
  })
})
