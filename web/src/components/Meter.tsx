export function Meter({
  label,
  value,
  max,
  format = (n: number) => n.toLocaleString(),
}: {
  label: string
  value: number
  max: number
  format?: (n: number) => string
}) {
  const pct = max > 0 ? Math.min(100, Math.max(0, (value / max) * 100)) : 0
  return (
    <div>
      <div className="mb-1 flex justify-between">
        <span className="label">{label}</span>
        <span>
          {format(value)} / {format(max)}
        </span>
      </div>
      <div
        role="progressbar"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={max}
        aria-valuenow={value}
        className="h-[7px] overflow-hidden rounded-[3px] bg-muted"
      >
        <div className="h-full bg-primary" style={{ width: `${pct}%` }} />
      </div>
    </div>
  )
}
