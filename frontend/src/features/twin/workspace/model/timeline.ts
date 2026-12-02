export interface TimelineState {
  minute: number
  playing: boolean
  /** Playback speed multiplier. 1x advances one simulated minute per real second. */
  speed: number
}

export const PLAYBACK_SPEEDS = [0.5, 1, 2, 4] as const
export type PlaybackSpeed = (typeof PLAYBACK_SPEEDS)[number]

/** At 1x, one simulated minute of the backend trajectory plays per real second. */
export const SIMULATED_MINUTES_PER_REAL_SECOND = 1

export function createTimeline(): TimelineState {
  return { minute: 0, playing: false, speed: 1 }
}

export function advanceTimeline(
  state: TimelineState,
  elapsedRealSeconds: number,
  durationMinutes: number,
): TimelineState {
  if (!state.playing || durationMinutes <= 0 || !Number.isFinite(elapsedRealSeconds)) {
    return { ...state, minute: clamp(state.minute, 0, durationMinutes) }
  }
  const next = state.minute + elapsedRealSeconds * state.speed * SIMULATED_MINUTES_PER_REAL_SECOND
  if (next >= durationMinutes) {
    return { ...state, minute: durationMinutes, playing: false }
  }
  return { ...state, minute: Math.max(0, next) }
}

export function seekTimeline(
  state: TimelineState,
  minute: number,
  durationMinutes: number,
): TimelineState {
  return { ...state, minute: clamp(minute, 0, durationMinutes) }
}

export function togglePlayback(state: TimelineState, durationMinutes: number): TimelineState {
  if (state.minute >= durationMinutes) {
    return { ...state, minute: 0, playing: true }
  }
  return { ...state, playing: !state.playing }
}

export function setPlaybackSpeed(state: TimelineState, speed: number): TimelineState {
  if (!Number.isFinite(speed) || speed <= 0) return state
  return { ...state, speed }
}

export function resetTimeline(state: TimelineState): TimelineState {
  return { ...state, minute: 0, playing: false }
}

export function formatTimelineMinute(minute: number): string {
  if (!Number.isFinite(minute)) return '0:00'
  const whole = Math.max(0, Math.floor(minute))
  const seconds = Math.round((minute - whole) * 60)
  if (seconds === 60) return `${whole + 1}:00`
  return `${whole}:${String(seconds).padStart(2, '0')}`
}

function clamp(value: number, lo: number, hi: number): number {
  if (!Number.isFinite(value)) return lo
  return Math.max(lo, Math.min(hi, value))
}
