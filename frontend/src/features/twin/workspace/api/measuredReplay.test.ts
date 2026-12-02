import { describe, expect, it } from 'vitest'
import {
  defaultReplayRange,
  formatReplayTimestamp,
  toDateTimeLocal,
  validateReplayRange,
} from './measuredReplay'

describe('measured replay range', () => {
  it('defaults to the last seven days of the available recorded range', () => {
    expect(
      defaultReplayRange({
        replay_available_from: '2020-01-01T00:00:00',
        replay_available_to: '2020-01-11T00:00:00',
      }),
    ).toEqual({ start: '2020-01-04T00:00', end: '2020-01-11T00:00' })
  })

  it('keeps the full range when it is shorter than seven days', () => {
    expect(
      defaultReplayRange({
        replay_available_from: '2020-01-01T00:00:00',
        replay_available_to: '2020-01-03T12:00:00',
      }),
    ).toEqual({ start: '2020-01-01T00:00', end: '2020-01-03T12:00' })
  })

  it('returns null when the model card has no usable replay range', () => {
    expect(
      defaultReplayRange({ replay_available_from: null, replay_available_to: null }),
    ).toBeNull()
    expect(
      defaultReplayRange({
        replay_available_from: '2020-01-02T00:00:00',
        replay_available_to: '2020-01-01T00:00:00',
      }),
    ).toBeNull()
  })

  it('validates the backend seven-day and ordering constraints', () => {
    expect(validateReplayRange({ start: '', end: '' })).toMatch(/start and end/i)
    expect(
      validateReplayRange({ start: '2020-01-02T00:00', end: '2020-01-01T00:00' }),
    ).toMatch(/after start/i)
    expect(
      validateReplayRange({ start: '2020-01-01T00:00', end: '2020-01-09T00:00' }),
    ).toMatch(/at most 7 days/i)
    expect(
      validateReplayRange({ start: '2020-01-01T00:00', end: '2020-01-08T00:00' }),
    ).toBeNull()
  })

  it('formats local datetime inputs without a timezone suffix', () => {
    expect(toDateTimeLocal(new Date(2020, 0, 2, 3, 4))).toBe('2020-01-02T03:04')
  })

  it('leaves an invalid timestamp visible rather than inventing a date', () => {
    expect(formatReplayTimestamp('not-a-date')).toBe('not-a-date')
  })
})
