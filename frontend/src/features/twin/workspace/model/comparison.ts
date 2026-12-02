import type { TwinScenarioSummary } from '../../../../api/generated/model'
import type { TwinSimulationResponse } from '../../../../api/generated/model'

export type ComparisonDirection = 'lower_better' | 'higher_better' | 'neutral'

export interface ComparisonRow {
  key: string
  label: string
  unit: string
  baseline: number
  scenario: number
  delta: number
  direction: ComparisonDirection
  /** True when the delta is in the preferred direction; null for neutral KPIs. */
  improved: boolean | null
  format: (value: number) => string
}

const SCENARIO_LABELS = {
  baseline: 'Baseline',
  leak: 'Injected air leak',
  continued_operation: 'Continued operation',
  maintenance_repair: 'Maintenance / repair',
} as const

const SCENARIO_DESCRIPTIONS = {
  baseline: 'Nominal governor-controlled operation without an injected fault.',
  leak: 'A constant pneumatic air leak is injected for the whole rollout.',
  continued_operation: 'The leak is allowed to progress without intervention.',
  maintenance_repair: 'A counterfactual repair intervention is applied at the selected minute.',
} as const

export function scenarioLabel(scenario: keyof typeof SCENARIO_LABELS): string {
  return SCENARIO_LABELS[scenario]
}

export function scenarioDescription(scenario: keyof typeof SCENARIO_DESCRIPTIONS): string {
  return SCENARIO_DESCRIPTIONS[scenario]
}

export function buildComparison(
  baseline: TwinSimulationResponse,
  scenario: TwinSimulationResponse,
): ComparisonRow[] {
  const b = baseline.summary
  const s = scenario.summary
  return [
    row('mean_load_duty', 'Mean load duty', 'fraction', b.mean_load_duty, s.mean_load_duty, 'lower_better', twoDecimals),
    row('peak_load_duty', 'Peak load duty', 'fraction', b.peak_load_duty, s.peak_load_duty, 'lower_better', twoDecimals),
    row('min_tp3_bar', 'Minimum TP3 pressure', 'bar', b.min_tp3_bar, s.min_tp3_bar, 'higher_better', oneDecimal),
    row('max_tp3_bar', 'Maximum TP3 pressure', 'bar', b.max_tp3_bar, s.max_tp3_bar, 'neutral', oneDecimal),
    row('lps_excursion_minutes', 'LPS excursion', 'min', b.lps_excursion_minutes, s.lps_excursion_minutes, 'lower_better', oneDecimal),
    row('time_above_duty_threshold_minutes', 'Time above duty threshold', 'min', b.time_above_duty_threshold_minutes, s.time_above_duty_threshold_minutes, 'lower_better', oneDecimal),
    row('final_oil_temp_c', 'Final oil temperature', 'degC', b.final_oil_temp_c, s.final_oil_temp_c, 'lower_better', oneDecimal),
    row('constraint_violations', 'Constraint violations', 'count', b.constraint_violations, s.constraint_violations, 'lower_better', zeroDecimals),
  ]
}

/** Descriptive comparison only; it is not a recommendation or an approval. */
export function comparisonSummary(rows: ComparisonRow[]): string {
  const improved = rows.filter((entry) => entry.improved === true).length
  const worsened = rows.filter((entry) => entry.improved === false).length
  if (improved === 0 && worsened === 0) {
    return 'No directional KPI difference was detected between the two simulated rollouts.'
  }
  if (improved > worsened) {
    return `The selected scenario improves ${improved} KPI(s) and worsens ${worsened} in this advisory rollout. Review trade-offs before any decision.`
  }
  if (worsened > improved) {
    return `The selected scenario worsens ${worsened} KPI(s) and improves ${improved} in this advisory rollout. It is not a recommendation.`
  }
  return `The selected scenario improves ${improved} KPI(s) and worsens ${worsened}; the trade-off is mixed.`
}

export function formatDelta(value: number, unit: string): string {
  if (!Number.isFinite(value)) return 'n/a'
  const sign = value > 0 ? '+' : ''
  if (unit === 'fraction') return `${sign}${(value * 100).toFixed(1)} pp`
  if (unit === 'count') return `${sign}${value.toFixed(0)}`
  return `${sign}${value.toFixed(1)} ${unit}`
}

export function scenarioKpiRows(summary: TwinScenarioSummary): Array<{ label: string; value: string }> {
  return [
    { label: 'Mean duty', value: summary.mean_load_duty.toFixed(2) },
    { label: 'Peak duty', value: summary.peak_load_duty.toFixed(2) },
    { label: 'Min TP3', value: `${summary.min_tp3_bar.toFixed(2)} bar` },
    { label: 'LPS excursion', value: `${summary.lps_excursion_minutes.toFixed(1)} min` },
    { label: 'Final oil', value: `${summary.final_oil_temp_c.toFixed(1)} degC` },
    { label: 'Violations', value: String(summary.constraint_violations) },
  ]
}

function row(
  key: string,
  label: string,
  unit: string,
  baseline: number,
  scenario: number,
  direction: ComparisonDirection,
  format: (value: number) => string,
): ComparisonRow {
  const delta = scenario - baseline
  let improved: boolean | null = null
  if (direction === 'lower_better') improved = delta < 0
  if (direction === 'higher_better') improved = delta > 0
  return { key, label, unit, baseline, scenario, delta, direction, improved, format }
}

function twoDecimals(value: number): string {
  return value.toFixed(2)
}

function oneDecimal(value: number): string {
  return value.toFixed(1)
}

function zeroDecimals(value: number): string {
  return value.toFixed(0)
}
