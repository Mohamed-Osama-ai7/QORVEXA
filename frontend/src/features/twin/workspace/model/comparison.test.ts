import { describe, expect, it } from 'vitest'
import { makeSimulation } from '../testFixtures'
import {
  buildComparison,
  comparisonSummary,
  formatDelta,
  scenarioDescription,
  scenarioKpiRows,
  scenarioLabel,
} from './comparison'

describe('comparison', () => {
  const baseline = makeSimulation('baseline')
  const leak = makeSimulation('leak')

  it('builds directional KPI rows', () => {
    const rows = buildComparison(baseline, leak)
    expect(rows).toHaveLength(8)
    const duty = rows.find((row) => row.key === 'mean_load_duty')
    expect(duty?.delta).toBeCloseTo(0.14)
    expect(duty?.improved).toBe(false)
    const minPressure = rows.find((row) => row.key === 'min_tp3_bar')
    expect(minPressure?.improved).toBe(false)
    const maxPressure = rows.find((row) => row.key === 'max_tp3_bar')
    expect(maxPressure?.improved).toBeNull()
  })

  it('summarises directional trade-offs without recommending', () => {
    const summary = comparisonSummary(buildComparison(baseline, leak))
    expect(summary).toContain('worsens')
    expect(summary).toContain('not a recommendation')
  })

  it('formats deltas by unit', () => {
    expect(formatDelta(0.14, 'fraction')).toBe('+14.0 pp')
    expect(formatDelta(-1.2, 'bar')).toBe('-1.2 bar')
    expect(formatDelta(2, 'count')).toBe('+2')
  })

  it('exposes scenario labels, descriptions and KPI cards', () => {
    expect(scenarioLabel('leak')).toBe('Injected air leak')
    expect(scenarioDescription('maintenance_repair')).toContain('repair')
    expect(scenarioKpiRows(leak.summary)).toEqual(
      expect.arrayContaining([{ label: 'Mean duty', value: '0.62' }]),
    )
  })
})
