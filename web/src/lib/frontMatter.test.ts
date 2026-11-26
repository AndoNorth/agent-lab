import { describe, expect, it } from 'vite-plus/test'
import { splitFrontMatter } from './frontMatter'

describe('splitFrontMatter', () => {
  it('reads the head and returns the body without it', () => {
    const { head, body } = splitFrontMatter(
      '---\ntag: bug\nsize: small\n---\n\n## Findings\n\ntext',
    )
    expect(head).toEqual({ tag: 'bug', size: 'small' })
    expect(body).toBe('## Findings\n\ntext')
  })

  it('keeps colons inside a value', () => {
    expect(splitFrontMatter('---\nbase_sha: a:b\n---\nx').head.base_sha).toBe('a:b')
  })

  it('returns the text as it is when there is no head or it is not closed', () => {
    expect(splitFrontMatter('just text')).toEqual({ head: {}, body: 'just text' })
    expect(splitFrontMatter('---\ntag: bug\nno end').head).toEqual({})
  })
})
