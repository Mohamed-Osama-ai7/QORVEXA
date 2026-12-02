import { simulateTwinScenario } from '../../../../api/generated/digital-twin/digital-twin'
import type {
  TwinSimulationRequest,
  TwinSimulationResponse,
} from '../../../../api/generated/model'
import { ApiError } from '../../../../api/http'
import type { TwinRunPair } from '../model/types'

export const DEFAULT_TWIN_PARAMS = {
  horizon_minutes: 60,
  initial_tp3_bar: 9.1,
  initial_oil_temp_c: 62,
  leak_rate_bar_per_min: 0.45,
  demand_factor: 1,
  repair_at_minute: 30,
} as const

export interface TwinRunParams {
  horizonMinutes: number
  leakRate: number
  demandFactor: number
  repairAtMinute: number
}

export const DEFAULT_RUN_PARAMS: TwinRunParams = {
  horizonMinutes: 60,
  leakRate: 0.45,
  demandFactor: 1,
  repairAtMinute: 30,
}

export async function runScenario(
  request: TwinSimulationRequest,
  signal: AbortSignal,
): Promise<TwinSimulationResponse> {
  const response = await simulateTwinScenario(request, { signal })
  if (response.status === 200) return response.data
  throw new ApiError(response.status, response.data)
}

/**
 * Run the baseline and the selected scenario with the same parameters so the comparison is
 * like-for-like. Both results are authoritative backend rollouts; the browser never simulates.
 */
export async function runScenarioPair(
  request: TwinSimulationRequest,
  signal: AbortSignal,
): Promise<TwinRunPair> {
  const selected = request.scenario ?? 'baseline'
  const [baseline, scenario] = await Promise.all([
    runScenario({ ...request, scenario: 'baseline' }, signal),
    runScenario({ ...request, scenario: selected }, signal),
  ])
  return { baseline, scenario }
}

export function toSimulationRequest(
  assetId: string,
  scenario: TwinSimulationRequest['scenario'],
  params: TwinRunParams,
): TwinSimulationRequest {
  return {
    asset_id: assetId,
    scenario,
    horizon_minutes: params.horizonMinutes,
    initial_tp3_bar: DEFAULT_TWIN_PARAMS.initial_tp3_bar,
    initial_oil_temp_c: DEFAULT_TWIN_PARAMS.initial_oil_temp_c,
    leak_rate_bar_per_min: params.leakRate,
    demand_factor: params.demandFactor,
    ...(scenario === 'maintenance_repair' ? { repair_at_minute: params.repairAtMinute } : {}),
  }
}
