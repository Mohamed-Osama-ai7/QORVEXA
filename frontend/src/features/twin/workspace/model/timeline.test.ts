import { describe, expect, it } from 'vitest'
import {
  advanceTimeline,
  createTimeline,
  formatTimelineMinute,
  resetTimeline,
  seekTimeline,
  setPlaybackSpeed,
  togglePlayback,
} from './timeline'

describe('timeline', () => {
  it('starts paused at zero', () => {
    expect(createTimeline()).toEqual({ minute: 0, playing: false, speed: 1 })
  })

  it('advances one simulated minute per real second at 1x', () => {
    const next = advanceTimeline({ minute: 0, playing: true, speed: 1 }, 0.5, 60)
    expect(next.minute).toBeCloseTo(0.5)
    expect(next.playing).toBe(true)
  })

  it('applies playback speed', () => {
    const next = advanceTimeline({ minute: 0, playing: true, speed: 4 }, 0.5, 60)
    expect(next.minute).toBeCloseTo(2)
  })

  it('stops at the end of the recorded window', () => {
    const next = advanceTimeline({ minute: 59.9, playing: true, speed: 1 }, 1, 60)
    expect(next.minute).toBe(60)
    expect(next.playing).toBe(false)
  })

  it('seeks within bounds and preserves playback state', () => {
    const next = seekTimeline({ minute: 5, playing: true, speed: 2 }, 200, 60)
    expect(next).toEqual({ minute: 60, playing: true, speed: 2 })
  })

  it('restarts from the beginning when play is pressed at the end', () => {
    const next = togglePlayback({ minute: 60, playing: false, speed: 1 }, 60)
    expect(next).toEqual({ minute: 0, playing: true, speed: 1 })
  })

  it('resets and validates speed', () => {
    expect(resetTimeline({ minute: 30, playing: true, speed: 2 })).toEqual({
      minute: 0,
      playing: false,
      speed: 2,
    })
    expect(setPlaybackSpeed({ minute: 0, playing: false, speed: 1 }, 0).speed).toBe(1)
    expect(setPlaybackSpeed({ minute: 0, playing: false, speed: 1 }, 2).speed).toBe(2)
  })

  it('formats minutes as m:ss', () => {
    expect(formatTimelineMinute(0)).toBe('0:00')
    expect(formatTimelineMinute(12.5)).toBe('12:30')
    expect(formatTimelineMinute(59.999)).toBe('60:00')
  })
})
