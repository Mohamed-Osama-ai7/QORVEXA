import type { TwinTrajectoryPoint } from '../../../../api/generated/model'

export interface TrajectorySegment {
  before: TwinTrajectoryPoint
  after: TwinTrajectoryPoint
  /** Fraction in [0, 1] between the two samples. */
  t: number
}

export function trajectoryDuration(points: TwinTrajectoryPoint[]): number {
  const last = points.at(-1)
  return last ? Math.max(0, last.minute) : 0
}

export function clampMinute(minute: number, duration: number): number {
  if (!Number.isFinite(minute)) return 0
  return Math.max(0, Math.min(duration, minute))
}

/**
 * Locate the two recorded samples surrounding `minute`.
 *
 * The backend trajectory is the authoritative sampled state. Interpolation is used only for
 * smooth visual playback; the inspection panel always reads the nearest recorded sample.
 */
export function findSegment(
  points: TwinTrajectoryPoint[],
  minute: number,
): TrajectorySegment | null {
  if (points.length === 0) return null
  const duration = trajectoryDuration(points)
  const target = clampMinute(minute, duration)
  const first = points[0]
  if (!first) return null
  if (target <= first.minute || points.length === 1) {
    return { before: first, after: first, t: 0 }
  }
  const last = points.at(-1)
  if (last && target >= last.minute) return { before: last, after: last, t: 0 }

  for (let index = 1; index < points.length; index += 1) {
    const after = points[index]
    const before = points[index - 1]
    if (!after || !before) continue
    if (target <= after.minute) {
      const span = after.minute - before.minute
      return { before, after, t: span <= 0 ? 0 : (target - before.minute) / span }
    }
  }
  const tail = points.at(-1)
  return tail ? { before: tail, after: tail, t: 0 } : null
}

export function interpolateTrajectory(
  points: TwinTrajectoryPoint[],
  minute: number,
): TwinTrajectoryPoint | null {
  const segment = findSegment(points, minute)
  if (segment === null) return null
  const { before, after, t } = segment
  if (before === after) return before
  return {
    minute: round(lerp(before.minute, after.minute, t), 2),
    tp3_bar: round(lerp(before.tp3_bar, after.tp3_bar, t), 3),
    reservoirs_bar: round(lerp(before.reservoirs_bar, after.reservoirs_bar, t), 3),
    oil_temp_c: round(lerp(before.oil_temp_c, after.oil_temp_c, t), 2),
    motor_loaded: t < 0.5 ? before.motor_loaded : after.motor_loaded,
    rolling_duty: round(lerp(before.rolling_duty, after.rolling_duty, t), 4),
    lps_active: t < 0.5 ? before.lps_active : after.lps_active,
    regime: t < 0.5 ? before.regime : after.regime,
    provenance_origin: 'simulated_projection',
  }
}

export function nearestTrajectoryPoint(
  points: TwinTrajectoryPoint[],
  minute: number,
): TwinTrajectoryPoint | null {
  if (points.length === 0) return null
  const segment = findSegment(points, minute)
  if (segment === null) return null
  return segment.t < 0.5 ? segment.before : segment.after
}

export type TrajectoryNumericKey =
  | 'tp3_bar'
  | 'reservoirs_bar'
  | 'oil_temp_c'
  | 'rolling_duty'

export interface TrajectorySeriesPoint {
  minute: number
  value: number
}

export function trajectorySeries(
  points: TwinTrajectoryPoint[],
  key: TrajectoryNumericKey,
): TrajectorySeriesPoint[] {
  return points.map((point) => ({ minute: point.minute, value: point[key] }))
}

/** Bounded downsample for sparklines; always preserves the last point. */
export function sampleTrajectory(
  points: TwinTrajectoryPoint[],
  maxPoints: number,
): TwinTrajectoryPoint[] {
  if (maxPoints <= 0 || points.length <= maxPoints) return points
  const step = Math.ceil(points.length / maxPoints)
  const sampled = points.filter((_, index) => index % step === 0)
  const last = points.at(-1)
  if (last && sampled.at(-1) !== last) sampled.push(last)
  return sampled
}

function lerp(a: number, b: number, t: number): number {
  return a + (b - a) * t
}

function round(value: number, digits: number): number {
  const factor = 10 ** digits
  return Math.round(value * factor) / factor
}
