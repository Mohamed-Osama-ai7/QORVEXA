import { describe, expect, it } from 'vitest'
import { makeTrajectory } from '../testFixtures'
import {
  clampMinute,
  findSegment,
  interpolateTrajectory,
  nearestTrajectoryPoint,
  sampleTrajectory,
  trajectoryDuration,
  trajectorySeries,
} from './telemetryMapping'

const trajectory = makeTrajectory('baseline')

describe('telemetryMapping', () => {
  it('reports duration from the last recorded sample', () => {
    expect(trajectoryDuration(trajectory)).toBe(60)
    expect(trajectoryDuration([])).toBe(0)
  })

  it('clamps minutes to the recorded window', () => {
    expect(clampMinute(-5, 60)).toBe(0)
    expect(clampMinute(75, 60)).toBe(60)
    expect(clampMinute(Number.NaN, 60)).toBe(0)
  })

  it('finds the surrounding segment and interpolates numeric values', () => {
    const segment = findSegment(trajectory, 7.5)
    expect(segment?.before.minute).toBe(5)
    expect(segment?.after.minute).toBe(10)
    expect(segment?.t).toBeCloseTo(0.5)
    const point = interpolateTrajectory(trajectory, 7.5)
    expect(point?.minute).toBe(7.5)
    expect(point?.tp3_bar).toBeCloseTo(9.03, 2)
    expect(point?.provenance_origin).toBe('simulated_projection')
  })

  it('uses the nearest recorded boolean state', () => {
    const point = interpolateTrajectory(trajectory, 47)
    expect(point?.lps_active).toBe(false)
  })

  it('returns the nearest recorded sample for inspection', () => {
    expect(nearestTrajectoryPoint(trajectory, 7.5)?.minute).toBe(10)
    expect(nearestTrajectoryPoint(trajectory, 2)?.minute).toBe(0)
    expect(nearestTrajectoryPoint([], 2)).toBeNull()
  })

  it('extracts a numeric series for charts', () => {
    const series = trajectorySeries(trajectory, 'oil_temp_c')
    expect(series).toHaveLength(13)
    expect(series[0]).toEqual({ minute: 0, value: 62 })
  })

  it('downsamples without losing the last point', () => {
    const sampled = sampleTrajectory(trajectory, 4)
    expect(sampled.length).toBeLessThanOrEqual(5)
    expect(sampled.at(-1)?.minute).toBe(60)
    expect(sampleTrajectory(trajectory, 100)).toHaveLength(13)
  })
})
