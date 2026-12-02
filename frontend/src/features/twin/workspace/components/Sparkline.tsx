export interface SparklineProps {
  values: number[]
  label: string
  color?: string
  width?: number
  height?: number
}

export function Sparkline({
  values,
  label,
  color = '#38bdf8',
  width = 260,
  height = 54,
}: SparklineProps) {
  if (values.length === 0) {
    return <p className="text-xs text-muted">No trajectory samples.</p>
  }
  const min = Math.min(...values)
  const max = Math.max(...values)
  const span = max - min || 1
  const padding = 4
  const points = values
    .map((value, index) => {
      const x = padding + (index / Math.max(1, values.length - 1)) * (width - padding * 2)
      const y = height - padding - ((value - min) / span) * (height - padding * 2)
      return `${x.toFixed(1)},${y.toFixed(1)}`
    })
    .join(' ')
  return (
    <svg
      role="img"
      aria-label={label}
      viewBox={`0 0 ${width} ${height}`}
      className="h-14 w-full"
      preserveAspectRatio="none"
    >
      <title>{label}</title>
      <path
        d={`M ${padding} ${height - padding} L ${points} L ${width - padding} ${height - padding} Z`}
        fill={color}
        opacity="0.12"
      />
      <polyline points={points} fill="none" stroke={color} strokeWidth="1.5" />
      <text x={padding} y={height - 1} fill="#8a96ad" fontSize="8">
        {min.toFixed(2)}
      </text>
      <text x={width - padding} y={height - 1} fill="#8a96ad" fontSize="8" textAnchor="end">
        {max.toFixed(2)}
      </text>
    </svg>
  )
}
