import { anomalyReplay } from '../../../../api/generated/anomaly/anomaly'
import type { AnomalyReplayParams, ModelInfo, ReplayResponse } from '../../../../api/generated/model'
import { ApiError } from '../../../../api/http'

export interface MeasuredReplayRange {
  start: string
  end: string
}

/** Fetch recorded telemetry-derived replay windows through the existing anomaly API. */
export async function fetchMeasuredReplay(
  params: AnomalyReplayParams,
  signal?: AbortSignal,
): Promise<ReplayResponse> {
  const response = await anomalyReplay(params, { signal })
  if (response.status === 200) return response.data
  throw new ApiError(response.status, response.data)
}

/**
 * Pick a bounded default replay window from the model card. The backend rejects ranges longer
 * than seven days, so the default is the last seven days of the available recorded range.
 */
export function defaultReplayRange(
  model: Pick<ModelInfo, 'replay_available_from' | 'replay_available_to'>,
): MeasuredReplayRange | null {
  if (!model.replay_available_from || !model.replay_available_to) return null
  const availableFrom = new Date(model.replay_available_from)
  const availableTo = new Date(model.replay_available_to)
  if (
    Number.isNaN(availableFrom.getTime()) ||
    Number.isNaN(availableTo.getTime()) ||
    availableTo.getTime() <= availableFrom.getTime()
  ) {
    return null
  }
  const sevenDaysMs = 7 * 24 * 60 * 60 * 1000
  const startMs = Math.max(availableFrom.getTime(), availableTo.getTime() - sevenDaysMs)
  return {
    start: toDateTimeLocal(new Date(startMs)),
    end: toDateTimeLocal(availableTo),
  }
}

export function validateReplayRange(range: MeasuredReplayRange): string | null {
  if (range.start === '' || range.end === '') return 'Choose a start and end time.'
  const start = new Date(range.start)
  const end = new Date(range.end)
  if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) {
    return 'Use a valid start and end time.'
  }
  if (end.getTime() <= start.getTime()) return 'End must be after start.'
  if (end.getTime() - start.getTime() > 7 * 24 * 60 * 60 * 1000) {
    return 'The replay range must be at most 7 days.'
  }
  return null
}

export function toDateTimeLocal(date: Date): string {
  const pad = (value: number) => String(value).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(
    date.getHours(),
  )}:${pad(date.getMinutes())}`
}

export function formatReplayTimestamp(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString(undefined, {
    year: 'numeric',
    month: 'short',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}
