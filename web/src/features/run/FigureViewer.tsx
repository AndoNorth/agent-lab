import { useRef, useState } from 'react'

import { svgSource } from '@/lib/figures'

// A drag shorter than this is a press, not a pan.
const DRAG_PX = 4

/**
 * A figure's image: opens fitted to the window, switches to its actual size on the next press and back on the one
 * after, and at actual size pans by drag. It shows the picture and runs nothing from it.
 */
export function FigureViewer({ svg, title }: { svg: string; title: string }) {
  const [actual, setActual] = useState(false)
  const frame = useRef<HTMLDivElement>(null)
  const drag = useRef<{ x: number; y: number; left: number; top: number; moved: boolean } | null>(
    null,
  )
  return (
    <div
      ref={frame}
      data-testid="figure-frame"
      className={`rounded-md border border-border bg-[#1f2430] ${
        actual ? 'max-h-[28rem] cursor-grab overflow-auto' : 'overflow-hidden'
      }`}
      onPointerDown={(event) => {
        if (!actual || !frame.current) return
        drag.current = {
          x: event.clientX,
          y: event.clientY,
          left: frame.current.scrollLeft,
          top: frame.current.scrollTop,
          moved: false,
        }
      }}
      onPointerMove={(event) => {
        const d = drag.current
        if (!d || !frame.current) return
        const dx = event.clientX - d.x
        const dy = event.clientY - d.y
        if (Math.abs(dx) + Math.abs(dy) > DRAG_PX) d.moved = true
        frame.current.scrollLeft = d.left - dx
        frame.current.scrollTop = d.top - dy
      }}
      onPointerUp={() => {
        // Kept until the click that follows a drag has passed, so a pan does not also switch the size.
        setTimeout(() => (drag.current = null), 0)
      }}
    >
      <button
        type="button"
        aria-label={actual ? `Fit ${title} to the window` : `Show ${title} at actual size`}
        aria-pressed={actual}
        onClick={() => {
          if (drag.current?.moved) return
          setActual((on) => !on)
        }}
        className={`block ${actual ? 'cursor-inherit' : 'w-full cursor-zoom-in'}`}
      >
        <img
          src={svgSource(svg)}
          alt={title}
          draggable={false}
          data-size={actual ? 'actual' : 'fit'}
          className={actual ? 'max-w-none select-none' : 'h-auto w-full select-none'}
        />
      </button>
    </div>
  )
}
