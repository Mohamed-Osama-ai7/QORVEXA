import { describe, expect, it } from 'vitest'
import {
  clampPixelRatio,
  QUALITY_SETTINGS,
  qualityLabel,
  recommendQuality,
} from './quality'

describe('quality governor', () => {
  it('keeps the current level until enough samples exist', () => {
    expect(recommendQuality([10, 12, 14], 'high')).toBe('high')
  })

  it('downgrades under sustained low frame rate', () => {
    expect(recommendQuality([20, 21, 19, 22, 20], 'high')).toBe('low')
  })

  it('moves high to balanced under moderate load', () => {
    expect(recommendQuality([35, 36, 34, 37, 35], 'high')).toBe('balanced')
  })

  it('upgrades balanced to high when there is headroom', () => {
    expect(recommendQuality([58, 60, 57, 59, 61], 'balanced')).toBe('high')
  })

  it('clamps device pixel ratio and labels levels', () => {
    expect(clampPixelRatio(3, 2)).toBe(2)
    expect(clampPixelRatio(0, 2)).toBe(1)
    expect(clampPixelRatio(Number.NaN, 2)).toBe(1)
    expect(qualityLabel('high')).toBe('High')
    expect(QUALITY_SETTINGS.low.flowParticles).toBeLessThan(QUALITY_SETTINGS.high.flowParticles)
  })
})
