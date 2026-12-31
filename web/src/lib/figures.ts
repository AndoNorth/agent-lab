import type { FigureNote } from './types'

/** An SVG as an image source. An `<img>` runs no script from the file, and the engine refuses one that carries any. */
export function svgSource(svg: string): string {
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`
}

/** The notes with words in them, as the round sends them. */
export function figureNotesFrom(notes: Record<string, string>): FigureNote[] {
  return Object.entries(notes)
    .filter(([, text]) => text.trim() !== '')
    .map(([figure_id, text]) => ({ figure_id, text: text.trim() }))
}
