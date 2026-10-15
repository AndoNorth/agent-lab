import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vite-plus/test'
import { Meter } from './Meter'

function fillWidth() {
  return (screen.getByRole('progressbar').firstElementChild as HTMLElement).style.width
}

describe('Meter', () => {
  it('exposes its value and bounds', () => {
    render(<Meter label="Tokens" value={25} max={100} />)

    const bar = screen.getByRole('progressbar', { name: 'Tokens' })
    expect(bar).toHaveAttribute('aria-valuenow', '25')
    expect(bar).toHaveAttribute('aria-valuemax', '100')
    expect(fillWidth()).toBe('25%')
  })

  it('clamps a value over the max to 100%', () => {
    render(<Meter label="Tokens" value={150} max={100} />)

    expect(fillWidth()).toBe('100%')
  })

  it('clamps a negative value to 0%', () => {
    render(<Meter label="Tokens" value={-5} max={100} />)

    expect(fillWidth()).toBe('0%')
  })

  it('shows 0% when the max is 0', () => {
    render(<Meter label="Tokens" value={10} max={0} />)

    expect(fillWidth()).toBe('0%')
  })
})
