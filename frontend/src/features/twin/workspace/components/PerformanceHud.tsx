import { qualityLabel, type QualityLevel } from '../model/quality'
import type { SceneMetrics } from '../scene/types'

export interface PerformanceHudProps {
  metrics: SceneMetrics | null
  quality: QualityLevel
  fallback: boolean
}

export function PerformanceHud({ metrics, quality, fallback }: PerformanceHudProps) {
  return (
    <section
      aria-label="Rendering performance"
      className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded border border-border bg-surface/80 px-2 py-1 font-mono text-[10px] text-muted"
    >
      <span className={fallback ? 'text-warn' : 'text-ok'}>
        {fallback ? 'Schematic fallback' : 'WebGL'}
      </span>
      <span>quality {qualityLabel(quality)}</span>
      {metrics ? (
        <>
          <span>{metrics.fps} fps</span>
          <span>{metrics.drawCalls} calls</span>
          <span>{formatTriangles(metrics.triangles)} tris</span>
          <span>{metrics.geometries} geo</span>
          <span>{metrics.textures} tex</span>
        </>
      ) : (
        <span>no GPU metrics</span>
      )}
    </section>
  )
}

function formatTriangles(value: number): string {
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(2)}M`
  if (value >= 1_000) return `${(value / 1_000).toFixed(1)}k`
  return String(value)
}
