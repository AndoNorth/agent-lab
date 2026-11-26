/** The `key: value` lines between the `---` fences at the top of an artifact, and the text after them. */
export function splitFrontMatter(text: string): { head: Record<string, string>; body: string } {
  if (!text.startsWith('---\n')) return { head: {}, body: text }
  const end = text.indexOf('\n---', 4)
  if (end < 0) return { head: {}, body: text }
  const head: Record<string, string> = {}
  for (const line of text.slice(4, end).split('\n')) {
    const at = line.indexOf(':')
    if (at > 0) head[line.slice(0, at).trim()] = line.slice(at + 1).trim()
  }
  return {
    head,
    body: text
      .slice(end + 4)
      .replace(/^\s*\n/, '')
      .trim(),
  }
}
