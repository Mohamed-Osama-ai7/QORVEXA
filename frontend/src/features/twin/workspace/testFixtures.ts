import type {
  AssetPassport,
  ModelInfo,
  ReplayResponse,
  TwinModelResponse,
  TwinSimulationRequestScenario,
  TwinSimulationResponse,
  TwinTrajectoryPoint,
  TwinValidationSummary,
} from '../../../api/generated/model'
import { TWIN_ASSET_ID } from './model/equipment'

export const assetPassportFixture: AssetPassport = {
  asset_id: TWIN_ASSET_ID,
  asset_type: 'air_production_unit',
  connected_dataset_ids: ['metropt3'],
  deployment_scope_note: 'Fixture asset for automated tests only.',
  failure_modes: [],
  model_applicability: [],
  name: 'MetroPT-3 APU compressor package',
  nominal_sampling_period_s: 10,
  operating_envelopes: { pressure: '7.0 to 10.0 bar' },
  operating_regimes: ['loaded', 'unloaded'],
  safety_boundary: 'advisory-read-only',
  sensors: [
    {
      sensor_id: 'TP3',
      display_name: 'Pneumatic panel pressure',
      kind: 'analog',
      unit: 'bar',
      physical_role: 'Compressor discharge pressure',
      valid_range: [0, 12],
      nominal_envelope: '7.0 to 10.0 bar',
    },
    {
      sensor_id: 'Reservoirs',
      display_name: 'Reservoir pressure',
      kind: 'analog',
      unit: 'bar',
      physical_role: 'Downstream reservoir pressure',
      valid_range: [0, 12],
      nominal_envelope: '7.0 to 10.0 bar',
    },
    {
      sensor_id: 'Oil_temperature',
      display_name: 'Oil temperature',
      kind: 'analog',
      unit: 'degC',
      physical_role: 'Lubricant thermal state',
      valid_range: [0, 120],
      nominal_envelope: '40 to 80 degC',
    },
    {
      sensor_id: 'LPS',
      display_name: 'Low pressure switch',
      kind: 'digital',
      unit: 'state',
      physical_role: 'Protection switch',
      valid_range: [0, 1],
      nominal_envelope: '0 (not active)',
    },
  ],
  site_or_domain: 'Fixture plant',
  system_context: 'MetroPT-3 air production unit.',
  unobserved_quantities: ['Flow rate', 'Motor RPM'],
}

export const validationFixture: TwinValidationSummary = {
  calibration_notes: ['Fixture validation summary.'],
  closed_loop_mae_10min_bar: 0.11,
  closed_loop_mae_60min_bar: 0.2,
  closed_loop_rmse_60min_bar: 0.24,
  constraint_violations: 0,
  heldout_normal_segments: 3,
  horizon_evaluations: [],
  leak_vs_normal_residual_ratio: 2.1,
  mae_10min_bar: 0.1,
  mae_60min_bar: 0.19,
  max_supported_closed_loop_horizon_minutes: 60,
  max_supported_duty_horizon_minutes: 60,
  max_supported_teacher_forced_horizon_minutes: 120,
  provenance_origin: 'empirical_validation',
  rmse_60min_bar: 0.23,
  sensitivity_checks: [],
  split_policy: 'Pre-evaluation calibration only.',
  step_halving_max_diff_bar: 0.01,
  train_cal_samples: 1000,
  unsupported_horizons: [],
}

export const twinModelFixture: TwinModelResponse = {
  asset_id: TWIN_ASSET_ID,
  advisory_note: 'Fixture model; not a live calibration.',
  governing_equations: ['dP/dt = k_charge - k_drain'],
  model_version: 'twin-fixture-v1',
  parameters: [
    {
      name: 'k_charge_bar_per_min',
      value: 0.42,
      unit: 'bar/min',
      identifiable: true,
      fit_source: 'fixture',
      uncertainty_note: 'Fixture parameter.',
    },
  ],
  provenance_origin: 'advisory_physics_twin',
  unidentifiable_parameters: [],
  validation: validationFixture,
}

export const anomalyModelFixture: ModelInfo = {
  data_kind: 'recorded_telemetry',
  dataset_id: 'metropt3',
  dataset_license: 'Fixture license',
  dataset_source: 'MetroPT-3 fixture',
  detector: 'fixture-detector',
  exceedance_at_threshold: 0.01,
  fault_injection: null,
  intended_use: 'Advisory anomaly review on recorded telemetry.',
  limitations: ['Fixture only.'],
  loeo: {
    events_detected: 1,
    events_total: 2,
    folds: [],
    mean_false_alarms_per_day: 0.1,
    mean_operating_false_alarms_per_day: 0.2,
    median_abs_delay_minutes: 12,
  },
  model_version: 'anomaly-fixture-v1',
  operator_reports: [
    {
      end: '2020-01-03T08:00:00',
      failure: 'Air leak',
      report_id: 'report-fixture-1',
      start: '2020-01-03T06:00:00',
    },
  ],
  persistence: 3,
  replay_available_from: '2020-01-01T00:00:00',
  replay_available_to: '2020-01-08T00:00:00',
  selected_as_default: true,
  selection_rationale: 'Fixture selection.',
  threshold: 0.72,
  training_period: ['2020-01-01', '2020-01-08'],
  window_length: '10 min',
}

export const replayFixture: ReplayResponse = {
  end: '2020-01-08T00:00:00',
  episodes: [
    {
      end: '2020-01-03T07:10:00',
      event_class: 'air_leak_alarm',
      hypothesis: 'Fixture air-leak hypothesis.',
      ongoing: false,
      peak_score: 0.91,
      raised_at: '2020-01-03T06:50:00',
      start: '2020-01-03T06:40:00',
      truncated: false,
      uncertainty_note: 'Fixture uncertainty note.',
    },
  ],
  model_version: 'anomaly-fixture-v1',
  operator_reports: [
    {
      end: '2020-01-03T08:00:00',
      failure: 'Air leak',
      report_id: 'report-fixture-1',
      start: '2020-01-03T06:00:00',
    },
  ],
  persistence: 3,
  start: '2020-01-01T00:00:00',
  threshold: 0.72,
  warnings: [
    {
      detector_name: 'fixture-detector',
      dominant_regime: 'loaded',
      end: '2020-01-03T07:10:00',
      hypothesis: 'Fixture warning hypothesis.',
      ongoing: false,
      raised_at: '2020-01-03T06:40:00',
      sources: ['TP3', 'Reservoirs'],
      start: '2020-01-03T06:40:00',
      truncated: false,
      uncertainty_note: 'Fixture warning uncertainty.',
      warning_kind: 'sensor_consistency_warning',
    },
  ],
  windows: [
    {
      event_class: 'informational',
      event_meaning: 'Fixture normal window.',
      evidence: [],
      exceedance: 0.2,
      n_samples: 60,
      regime: {
        confidence: 'confirmed',
        load_duty: 0.41,
        missing_signals: [],
        quality_flags: [],
        reason: 'Fixture normal regime.',
        regime: 'loaded',
        summary: 'Loaded and stable.',
      },
      score: 0.12,
      status: 'normal',
      warning_active: false,
      window_end: '2020-01-03T06:10:00',
      window_start: '2020-01-03T06:00:00',
    },
    {
      event_class: 'air_leak_alarm',
      event_meaning: 'Fixture anomalous window.',
      evidence: [
        {
          feature: 'tp3_roll_mean',
          group: 'pressure',
          group_label: 'Leak evidence',
          meaning: 'Compressor discharge pressure deviation.',
          novel: false,
          robust_z: 3.4,
          training_median: 8.9,
          value: 7.2,
        },
      ],
      exceedance: 0.01,
      n_samples: 60,
      regime: {
        confidence: 'confirmed',
        load_duty: 0.78,
        missing_signals: [],
        quality_flags: [],
        reason: 'Fixture loaded regime.',
        regime: 'loaded',
        summary: 'Loaded with high duty.',
      },
      score: 0.91,
      status: 'anomalous',
      warning_active: true,
      window_end: '2020-01-03T06:50:00',
      window_start: '2020-01-03T06:40:00',
    },
  ],
}

export function makeTrajectory(
  scenario: TwinSimulationRequestScenario,
): TwinTrajectoryPoint[] {
  return Array.from({ length: 13 }, (_, index) => {
    const minute = index * 5
    const t = minute / 60
    const leak = scenario === 'leak' || scenario === 'continued_operation'
    const repaired = scenario === 'maintenance_repair' && minute >= 30
    const pressureBase = leak && !repaired ? 9.1 - 3.0 * t : 9.1 - 0.55 * t
    const dutyBase = leak && !repaired ? 0.42 + 0.38 * t : 0.42 + 0.12 * t
    return {
      minute,
      tp3_bar: round(pressureBase, 2),
      reservoirs_bar: round(pressureBase - 0.25, 2),
      oil_temp_c: round(62 + (leak && !repaired ? 16 : 6) * t, 1),
      motor_loaded: true,
      rolling_duty: round(Math.min(1, dutyBase), 2),
      lps_active: leak && !repaired && minute >= 45,
      regime: 'loaded',
      provenance_origin: 'simulated_projection',
    }
  })
}

export function makeSimulation(
  scenario: TwinSimulationRequestScenario,
  options: { horizonSupported?: boolean; constraintViolations?: number } = {},
): TwinSimulationResponse {
  const leak = scenario === 'leak' || scenario === 'continued_operation'
  const horizonSupported = options.horizonSupported ?? true
  return {
    advisory_note: 'Fixture rollout. Simulated projection, not a measurement.',
    asset_id: TWIN_ASSET_ID,
    horizon_support_status: horizonSupported
      ? 'supported_closed_loop'
      : 'unsupported_closed_loop_horizon',
    horizon_supported: horizonSupported,
    ...(horizonSupported
      ? {}
      : { horizon_warning: 'Requested horizon exceeds the validated closed-loop horizon.' }),
    params_used: twinModelFixture.parameters,
    provenance_origin: 'simulated_projection',
    scenario,
    summary: {
      advisory_interpretation: 'Fixture comparison only.',
      constraint_violations: options.constraintViolations ?? (leak ? 2 : 0),
      final_oil_temp_c: leak ? 76 : 68,
      lps_excursion_minutes: leak ? 15 : 0,
      max_tp3_bar: 9.1,
      mean_load_duty: leak ? 0.62 : 0.48,
      min_tp3_bar: leak ? 6.1 : 8.5,
      peak_load_duty: leak ? 0.82 : 0.62,
      scenario,
      time_above_duty_threshold_minutes: leak ? 20 : 0,
    },
    trajectory: makeTrajectory(scenario),
    unidentifiable_parameters: [],
  }
}

export function meResponse(permissions: string[] = ['asset:read']) {
  return new Response(
    JSON.stringify({
      actor_id: 'eng-1',
      tenant_id: 'acme',
      roles: ['engineer'],
      permissions,
      asset_ids: [TWIN_ASSET_ID],
    }),
    { status: 200, headers: { 'Content-Type': 'application/json' } },
  )
}

export function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function round(value: number, digits: number): number {
  const factor = 10 ** digits
  return Math.round(value * factor) / factor
}
