import { describe, expect, it } from 'vite-plus/test'
import { specSections } from './specSections'

// Intent: speccing story 6, the superpowers spec is shown by its sections.
describe('specSections', () => {
  it('splits the spec at its second-level headings and keeps the lead text', () => {
    const body = [
      'Sign every webhook.',
      '',
      '## Intent',
      'Receivers verify us.',
      '',
      '## Goals',
      '- one',
      '- two',
    ].join('\n')
    expect(specSections(body)).toEqual([
      { title: '', text: 'Sign every webhook.' },
      { title: 'Intent', text: 'Receivers verify us.' },
      { title: 'Goals', text: '- one\n- two' },
    ])
  })

  it('keeps a heading inside a code fence in its section and leaves ### headings alone', () => {
    const body = ['## Design', '### Flow', '```', '## not a section', '```'].join('\n')
    expect(specSections(body)).toEqual([
      { title: 'Design', text: '### Flow\n```\n## not a section\n```' },
    ])
  })
})
