export type ChangeKind = 'added' | 'edited' | 'removed'

export interface DiffUnit {
  /** `same` units render plainly. A `removed` unit is a collapsed row and carries the old text. */
  status: 'same' | ChangeKind
  /** Markdown to render. Words that changed inside an edited block are wrapped as `[word](#changed)`. */
  text: string
  /** For list and table units: which line of `text` starts a changed item or row. */
  rows: Map<number, 'added' | 'edited'>
  /** The first sentence of a removed block. */
  summary?: string
}

/** A run of adjacent changed units, as indexes into `units`. */
export interface Change {
  kind: ChangeKind
  from: number
  to: number
}

export interface SpecDiff {
  units: DiffUnit[]
  changes: Change[]
}

/** One thing that is compared: a heading, a paragraph, a code block, a list item or a table row. */
interface Atom {
  kind: string
  text: string
  unit: number
  /** First line of the atom inside its unit, 1-based. */
  line: number
}

interface Unit {
  kind: string
  lines: string[]
}

const LIST_ITEM = /^\s*([-*+]|\d+[.)])\s/
const isTableLine = (line: string) => line.trimStart().startsWith('|')

/** Splits markdown into units (a heading, paragraph, code block, whole list or whole table) and their atoms. */
function parse(markdown: string): { units: Unit[]; atoms: Atom[] } {
  const units: Unit[] = []
  const atoms: Atom[] = []
  const lines = markdown.split('\n')
  // The unit being filled and the atom being extended by continuation lines.
  const at: { unit: Unit | null; atom: Atom | null } = { unit: null, atom: null }
  const unitOf = (kind: string): Unit => {
    if (at.unit?.kind === kind) return at.unit
    at.unit = { kind, lines: [] }
    units.push(at.unit)
    return at.unit
  }
  const push = (unit: Unit, atomKind: string | null, line: string): void => {
    unit.lines.push(line)
    if (atomKind) {
      at.atom = { kind: atomKind, text: line, unit: units.length - 1, line: unit.lines.length }
      atoms.push(at.atom)
    } else if (at.atom) at.atom.text += `\n${line}`
  }
  let fenced = false
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i]
    if (fenced) {
      push(unitOf('code'), null, line)
      if (line.startsWith('```')) fenced = false
      continue
    }
    if (!line.trim()) {
      // A blank line between two list items keeps one list.
      const next = lines.slice(i + 1).find((l) => l.trim())
      if (at.unit?.kind === 'list' && next !== undefined && LIST_ITEM.test(next))
        at.unit.lines.push(line)
      else at.unit = null
      continue
    }
    if (line.startsWith('```')) {
      at.unit = null
      push(unitOf('code'), 'code', line)
      fenced = true
    } else if (/^#{1,6}\s/.test(line)) {
      at.unit = null
      push(unitOf('heading'), 'heading', line)
    } else if (isTableLine(line)) {
      const unit = unitOf('table')
      // The second line of a table is its alignment row, which is not content.
      if (unit.lines.length === 1) unit.lines.push(line)
      else push(unit, 'row', line)
    } else if (LIST_ITEM.test(line)) {
      push(unitOf('list'), 'item', line)
    } else if (at.unit?.kind === 'list' && /^\s/.test(line)) {
      push(at.unit, null, line)
    } else {
      const unit = unitOf('paragraph')
      push(unit, unit.lines.length === 0 ? 'paragraph' : null, line)
    }
  }
  return { units, atoms }
}

const words = (text: string) => new Set(text.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? [])

/** Shared words over all words, 0 to 1. */
function similarity(a: string, b: string): number {
  const x = words(a)
  const y = words(b)
  const shared = [...x].filter((w) => y.has(w)).length
  const all = new Set([...x, ...y]).size
  return all === 0 ? 0 : shared / all
}

const THRESHOLD = 0.5

/** Pairs old and new atoms in document order: exact text first (longest common subsequence), then similar ones. */
function match(before: Atom[], after: Atom[]): Map<number, number> {
  const n = before.length
  const m = after.length
  const lcs = Array.from({ length: n + 1 }, () => new Array<number>(m + 1).fill(0))
  for (let i = n - 1; i >= 0; i--)
    for (let j = m - 1; j >= 0; j--)
      lcs[i][j] =
        before[i].text === after[j].text
          ? lcs[i + 1][j + 1] + 1
          : Math.max(lcs[i + 1][j], lcs[i][j + 1])
  const pairs = new Map<number, number>() // new index -> old index
  for (let i = 0, j = 0; i < n && j < m;) {
    if (before[i].text === after[j].text) pairs.set(j++, i++)
    else if (lcs[i + 1][j] >= lcs[i][j + 1]) i++
    else j++
  }
  // Between two exact pairs, similar atoms of the same kind pair up in order.
  let oldFrom = 0
  let newFrom = 0
  const gaps: [number, number, number, number][] = []
  for (const [j, i] of [...pairs].sort((p, q) => p[0] - q[0])) {
    gaps.push([oldFrom, i, newFrom, j])
    oldFrom = i + 1
    newFrom = j + 1
  }
  gaps.push([oldFrom, n, newFrom, m])
  for (const [o1, o2, n1, n2] of gaps) {
    let cursor = o1
    for (let j = n1; j < n2; j++) {
      let best = -1
      let bestScore = THRESHOLD
      for (let i = cursor; i < o2; i++) {
        if (before[i].kind !== after[j].kind) continue
        const score = similarity(before[i].text, after[j].text)
        if (score >= bestScore) {
          best = i
          bestScore = score
        }
      }
      if (best >= 0) {
        pairs.set(j, best)
        cursor = best + 1
      }
    }
  }
  return pairs
}

/** A word that can be wrapped as link text without breaking the markdown around it. */
const plainWord = /^[\p{L}\p{N}][\p{L}\p{N}'’.,;:!?-]*$/u

/** The new text with the words that are not in the old text wrapped as `[words](#changed)`. */
function markWords(old: string, next: string): string {
  const oldWords = old.split(/\s+/).filter(Boolean)
  const parts = next.split(/(\s+)/) // words at even positions, whitespace at odd
  const tokens = parts.filter((_, i) => i % 2 === 0)
  const lcs = Array.from({ length: oldWords.length + 1 }, () =>
    new Array<number>(tokens.length + 1).fill(0),
  )
  for (let i = oldWords.length - 1; i >= 0; i--)
    for (let j = tokens.length - 1; j >= 0; j--)
      lcs[i][j] =
        oldWords[i] === tokens[j] ? lcs[i + 1][j + 1] + 1 : Math.max(lcs[i + 1][j], lcs[i][j + 1])
  const kept = new Set<number>()
  for (let i = 0, j = 0; i < oldWords.length && j < tokens.length;) {
    if (oldWords[i] === tokens[j]) {
      kept.add(j++)
      i++
    } else if (lcs[i + 1][j] >= lcs[i][j + 1]) i++
    else j++
  }
  const first = tokens.findIndex(Boolean)
  let out = ''
  let run: string[] = []
  const flush = () => {
    if (run.length) out += `[${run.join(' ')}](#changed)`
    run = []
  }
  tokens.forEach((token, j) => {
    const gap = parts[j * 2 - 1] ?? ''
    // The first word of an atom can be a list marker, so it is never wrapped.
    const wrap = j > first && !kept.has(j) && plainWord.test(token)
    if (wrap && run.length && !gap.includes('\n')) {
      run.push(token)
      return
    }
    flush()
    out += gap
    if (wrap) run = [token]
    else out += token
  })
  flush()
  return out
}

function firstSentence(text: string): string {
  const plain = text
    .replace(/^[\s#>*+-]+|^\d+[.)]\s+/g, '')
    .replace(/[`*_|]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
  const end = /[.!?](\s|$)/.exec(plain)
  const sentence = end ? plain.slice(0, end.index + 1) : plain
  return sentence.length > 120 ? `${sentence.slice(0, 117)}...` : sentence
}

/** The first sentence of a removed stretch, led by its heading when it had one. */
function summarize(group: Atom[]): string {
  const heading = group[0].kind === 'heading' ? group[0] : undefined
  const body = group.find((a) => a.kind !== 'heading')
  const title = heading ? firstSentence(heading.text) : ''
  const sentence = body ? firstSentence(body.text) : ''
  return title && sentence ? `${title}: ${sentence}` : title || sentence
}

/** Compares a spec with the version before it, block by block. */
export function diffSpec(previous: string | null, next: string): SpecDiff {
  const after = parse(next)
  const units: DiffUnit[] = after.units.map((u) => ({
    status: 'same',
    text: u.lines.join('\n'),
    rows: new Map(),
  }))
  if (previous === null) return { units, changes: [] }

  const before = parse(previous)
  const pairs = match(before.atoms, after.atoms)
  const lines = after.units.map((u) => [...u.lines])
  const touched = after.units.map(() => ({ added: 0, edited: 0, atoms: 0 }))
  after.atoms.forEach((atom, j) => {
    const unit = units[atom.unit]
    const stats = touched[atom.unit]
    stats.atoms++
    const i = pairs.get(j)
    if (i === undefined) {
      stats.added++
      unit.rows.set(atom.line, 'added')
    } else if (before.atoms[i].text !== atom.text) {
      stats.edited++
      unit.rows.set(atom.line, 'edited')
      const marked = markWords(before.atoms[i].text, atom.text).split('\n')
      lines[atom.unit].splice(atom.line - 1, marked.length, ...marked)
    }
  })
  units.forEach((unit, u) => {
    unit.text = lines[u].join('\n')
    const { added, edited, atoms } = touched[u]
    if (added + edited > 0) unit.status = added === atoms ? 'added' : 'edited'
    // Single-block units carry their status directly, so only lists and tables keep row marks.
    if (after.units[u].kind !== 'list' && after.units[u].kind !== 'table') unit.rows.clear()
  })

  // A removed row goes after the unit that held the old block's nearest matched predecessor.
  const oldToNew = new Map([...pairs].map(([j, i]) => [i, j]))
  const result: DiffUnit[] = []
  const at = new Map<number, DiffUnit[]>() // insert after this new unit (-1: before the first)
  for (let i = 0; i < before.atoms.length;) {
    if (oldToNew.has(i)) {
      i++
      continue
    }
    const group: Atom[] = []
    const anchor = (() => {
      for (let k = i - 1; k >= 0; k--)
        if (oldToNew.has(k)) return after.atoms[oldToNew.get(k) as number].unit
      return -1
    })()
    while (i < before.atoms.length && !oldToNew.has(i)) group.push(before.atoms[i++])
    const text = group.map((a) => a.text).join('\n')
    at.set(anchor, [
      ...(at.get(anchor) ?? []),
      { status: 'removed', text, rows: new Map(), summary: summarize(group) },
    ])
  }
  result.push(...(at.get(-1) ?? []))
  units.forEach((unit, u) => result.push(unit, ...(at.get(u) ?? [])))

  const changes: Change[] = []
  result.forEach((unit, index) => {
    if (unit.status === 'same') return
    const last = changes[changes.length - 1]
    if (last && last.to === index - 1) {
      last.to = index
      if (last.kind !== unit.status) last.kind = 'edited'
    } else changes.push({ kind: unit.status, from: index, to: index })
  })
  return { units: result, changes }
}
