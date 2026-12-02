import { describe, expect, it } from 'vitest'
import { assetPassportFixture, makeSimulation, makeTrajectory } from '../testFixtures'
import {
  assessHealth,
  buildEquipmentRegistry,
  deriveAlarms,
  deriveEquipmentOperatingState,
  deriveVisualState,
  findEquipment,
  formatChannelValue,
  readChannelValue,
  TWIN_ASSET_ID,
} from './equipment'

const registry = buildEquipmentRegistry(assetPassportFixture)
const leakResponse = makeSimulation('leak', {
  horizonSupported: false,
  constraintViolations: 3,
})
const leakPoint = makeTrajectory('leak')[10]
if (!leakPoint) throw new Error('Fixture trajectory is missing the expected sample')

describe('equipment registry', () => {
  it('builds one asset root and seven logical component nodes', () => {
    expect(registry).toHaveLength(8)
    const root = registry.find((entity) => entity.id === TWIN_ASSET_ID)
    expect(root?.parentId).toBeUndefined()
    expect(root?.sceneNodeId).toBe('apu-package')
    expect(registry.filter((entity) => entity.parentId === TWIN_ASSET_ID)).toHaveLength(7)
  })

  it('maps passport sensors to components and never claims measured values', () => {
    const compressor = findEquipment(registry, `${TWIN_ASSET_ID}.compressor`)
    expect(compressor?.sensorIds).toContain('TP3')
    expect(compressor?.telemetry.every((binding) => binding.source !== 'measured')).toBe(true)
    expect(compressor?.telemetry.some((binding) => binding.source === 'simulated')).toBe(true)
  })

  it('keeps stable ids and works without a passport', () => {
    const fallback = buildEquipmentRegistry()
    expect(fallback.map((entity) => entity.id)).toEqual(registry.map((entity) => entity.id))
    expect(fallback[0]?.name).toContain('MetroPT-3')
  })
})

describe('equipment state derivation', () => {
  it('maps a trajectory point to animation-only visual state', () => {
    const visual = deriveVisualState(leakPoint, leakResponse)
    expect(visual).not.toBeNull()
    expect(visual?.lpsActive).toBe(true)
    expect(visual?.alarm).toBe(1)
    expect(visual?.driveSpeed).toBeGreaterThan(0)
    expect(visual?.flow).toBeGreaterThan(0)
    expect(visual?.heat).toBeGreaterThan(0.5)
  })

  it('derives component-specific operating states', () => {
    const motor = findEquipment(registry, `${TWIN_ASSET_ID}.motor`)
    const cooler = findEquipment(registry, `${TWIN_ASSET_ID}.cooler`)
    const valve = findEquipment(registry, `${TWIN_ASSET_ID}.valve`)
    const panel = findEquipment(registry, `${TWIN_ASSET_ID}.panel`)
    expect(motor && deriveEquipmentOperatingState(motor, leakPoint, leakResponse, 'success')).toBe(
      'warning',
    )
    expect(cooler && deriveEquipmentOperatingState(cooler, leakPoint, leakResponse, 'success')).toBe(
      'critical',
    )
    expect(valve && deriveEquipmentOperatingState(valve, leakPoint, leakResponse, 'success')).toBe(
      'critical',
    )
    expect(panel && deriveEquipmentOperatingState(panel, leakPoint, leakResponse, 'success')).toBe(
      'warning',
    )
    expect(motor && deriveEquipmentOperatingState(motor, null, null, 'idle')).toBe('offline')
    expect(motor && deriveEquipmentOperatingState(motor, null, null, 'loading')).toBe('simulating')
  })

  it('assesses health and emits advisory alarms', () => {
    const health = assessHealth(leakPoint, leakResponse)
    expect(health.status).toBe('critical')
    expect(health.score).toBeLessThan(50)
    expect(health.reasons.length).toBeGreaterThan(0)

    const alarms = deriveAlarms(leakPoint, leakResponse)
    expect(alarms.map((alarm) => alarm.id)).toEqual(
      expect.arrayContaining([
        'lps-active',
        'duty-high',
        'oil-high',
        'constraint-violation',
        'horizon-unsupported',
      ]),
    )
    expect(alarms.every((alarm) => alarm.source === 'simulated')).toBe(true)
  })

  it('returns an explicit unknown health state when no rollout is loaded', () => {
    expect(assessHealth(null, null)).toEqual({
      status: 'unknown',
      score: 0,
      reasons: ['No simulation result is loaded.'],
    })
    expect(deriveAlarms(null, null)).toEqual([])
  })
})

describe('channel values', () => {
  it('reads supported channels and formats them without inventing units', () => {
    expect(readChannelValue('pressure.tp3', leakPoint, leakResponse)).toBeCloseTo(6.6)
    expect(formatChannelValue('pressure.tp3', 6.6)).toBe('6.60')
    expect(formatChannelValue('oil.temperature', 75.3)).toBe('75.3')
    expect(formatChannelValue('load.duty', 0.736)).toBe('0.74 (74%)')
    expect(formatChannelValue('motor.loaded', true)).toBe('Yes')
    expect(formatChannelValue('regime', 'loaded')).toBe('Loaded')
  })

  it('returns null and a clear label for unsupported channels', () => {
    expect(readChannelValue('motor.rpm', leakPoint, leakResponse)).toBeNull()
    expect(formatChannelValue('motor.rpm', null)).toBe('Not available')
  })
})
