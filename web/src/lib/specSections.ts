export interface SpecSection {
  /** The `##` heading text, empty for the text before the first heading. */
  heading: string
  /** The section as written, heading line included. */
  text: string
}

/** Splits a spec body at its `##` headings. A heading inside a fenced block is not a heading. */
export function splitSections(body: string): SpecSection[] {
  const sections: SpecSection[] = []
  let fenced = false
  let current: string[] = []
  let heading = ''
  const flush = () => {
    const text = current.join('\n').trim()
    if (text) sections.push({ heading, text })
  }
  for (const line of body.split('\n')) {
    if (line.startsWith('```')) fenced = !fenced
    const found = !fenced && /^##\s+(.*)$/.exec(line)
    if (found) {
      flush()
      heading = found[1].trim()
      current = [line]
    } else {
      current.push(line)
    }
  }
  flush()
  return sections
}

/** The headings whose section is new or reads differently from the same heading in the earlier version. */
export function changedHeadings(previous: string | null, next: string): Set<string> {
  if (previous === null) return new Set()
  const before = new Map(splitSections(previous).map((s) => [s.heading, s.text]))
  return new Set(
    splitSections(next)
      .filter((s) => before.get(s.heading) !== s.text)
      .map((s) => s.heading),
  )
}
