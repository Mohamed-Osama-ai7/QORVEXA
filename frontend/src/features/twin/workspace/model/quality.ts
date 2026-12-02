export type QualityLevel = 'high' | 'balanced' | 'low'

export interface QualitySettings {
  level: QualityLevel
  maxPixelRatio: number
  shadows: boolean
  antialias: boolean
  flowParticles: number
  lodDistanceScale: number
}

export const QUALITY_SETTINGS: Record<QualityLevel, QualitySettings> = {
  high: {
    level: 'high',
    maxPixelRatio: 2,
    shadows: true,
    antialias: true,
    flowParticles: 72,
    lodDistanceScale: 1,
  },
  balanced: {
    level: 'balanced',
    maxPixelRatio: 1.5,
    shadows: false,
    antialias: true,
    flowParticles: 36,
    lodDistanceScale: 0.8,
  },
  low: {
    level: 'low',
    maxPixelRatio: 1,
    shadows: false,
    antialias: false,
    flowParticles: 16,
    lodDistanceScale: 0.55,
  },
}

/**
 * Choose a rendering quality level from recent frame rates.
 *
 * Hysteresis prevents rapid oscillation between levels. A single slow sample never downgrades;
 * the caller passes a rolling window of samples.
 */
export function recommendQuality(
  fpsSamples: number[],
  current: QualityLevel,
): QualityLevel {
  const usable = fpsSamples.filter((fps) => Number.isFinite(fps) && fps > 0)
  if (usable.length < 5) return current
  const average = usable.reduce((sum, fps) => sum + fps, 0) / usable.length

  if (average < 26) return 'low'
  if (average < 42 && current === 'high') return 'balanced'
  if (average > 56 && current === 'balanced') return 'high'
  if (average > 48 && current === 'low') return 'balanced'
  return current
}

export function clampPixelRatio(devicePixelRatio: number, maxPixelRatio: number): number {
  if (!Number.isFinite(devicePixelRatio) || devicePixelRatio <= 0) return 1
  return Math.max(1, Math.min(devicePixelRatio, maxPixelRatio))
}

export function qualityLabel(level: QualityLevel): string {
  if (level === 'high') return 'High'
  if (level === 'balanced') return 'Balanced'
  return 'Low / compatibility'
}
