export interface SpecSection {
  title: string
  text: string
}

/** The spec's `## ` sections in order. Text before the first heading is kept as a section with no title. */
export function specSections(body: string): SpecSection[] {
  const sections: SpecSection[] = []
  let current: { title: string; lines: string[] } | null = { title: '', lines: [] }
  let fenced = false
  for (const line of body.split('\n')) {
    if (/^\s*(```|~~~)/.test(line)) fenced = !fenced
    const heading = !fenced ? /^##\s+(.+?)\s*$/.exec(line) : null
    if (heading) {
      if (current) sections.push({ title: current.title, text: current.lines.join('\n').trim() })
      current = { title: heading[1], lines: [] }
    } else {
      current?.lines.push(line)
    }
  }
  if (current) sections.push({ title: current.title, text: current.lines.join('\n').trim() })
  return sections.filter((s) => s.title !== '' || s.text !== '')
}
