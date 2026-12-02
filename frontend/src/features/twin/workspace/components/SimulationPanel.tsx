import type { TwinSimulationRequestScenario } from '../../../../api/generated/model'
import type { TwinRunParams } from '../api/twinApi'
import { scenarioDescription, scenarioLabel } from '../model/comparison'

const SCENARIOS: TwinSimulationRequestScenario[] = [
  'baseline',
  'leak',
  'continued_operation',
  'maintenance_repair',
]

export type RunStatus = 'idle' | 'loading' | 'success' | 'error'

export interface SimulationPanelProps {
  scenario: TwinSimulationRequestScenario
  params: TwinRunParams
  status: RunStatus
  error: string | null
  lastRunScenario: TwinSimulationRequestScenario | null
  horizonSupported: boolean | null
  onScenarioChange: (scenario: TwinSimulationRequestScenario) => void
  onParamsChange: (params: TwinRunParams) => void
  onRun: () => void
  onCancel: () => void
}

export function SimulationPanel({
  scenario,
  params,
  status,
  error,
  lastRunScenario,
  horizonSupported,
  onScenarioChange,
  onParamsChange,
  onRun,
  onCancel,
}: SimulationPanelProps) {
  const errors = validateParams(params, scenario)
  const loading = status === 'loading'
  const mismatch = lastRunScenario !== null && lastRunScenario !== scenario

  const update = (key: keyof TwinRunParams, raw: string) => {
    const value = Number(raw)
    onParamsChange({ ...params, [key]: Number.isFinite(value) ? value : 0 })
  }

  return (
    <section aria-label="Simulation controls" className="flex flex-col gap-3">
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-sm font-semibold text-ink">Counterfactual scenario</h2>
        <span className="rounded border border-warn/40 bg-warn/10 px-1.5 py-0.5 text-[9px] uppercase tracking-wide text-warn">
          Advisory
        </span>
      </div>

      <fieldset className="grid grid-cols-2 gap-1.5">
        <legend className="sr-only">Scenario</legend>
        {SCENARIOS.map((option) => {
          const active = option === scenario
          return (
            <button
              key={option}
              type="button"
              aria-pressed={active}
              onClick={() => onScenarioChange(option)}
              className={`rounded border px-2 py-1.5 text-left text-[11px] leading-tight focus:outline-none focus-visible:ring-1 focus-visible:ring-accent ${
                active
                  ? 'border-accent bg-accent/10 text-ink'
                  : 'border-border bg-surface text-muted hover:border-accent/50'
              }`}
            >
              {scenarioLabel(option)}
            </button>
          )
        })}
      </fieldset>
      <p className="text-[10px] leading-relaxed text-muted">{scenarioDescription(scenario)}</p>

      <div className="grid grid-cols-2 gap-2">
        <NumberField
          label="Horizon"
          unit="min"
          value={params.horizonMinutes}
          min={10}
          max={240}
          step={5}
          onChange={(raw) => update('horizonMinutes', raw)}
        />
        <NumberField
          label="Leak rate"
          unit="bar/min"
          value={params.leakRate}
          min={0}
          max={1.5}
          step={0.05}
          onChange={(raw) => update('leakRate', raw)}
        />
        <NumberField
          label="Demand factor"
          unit="x"
          value={params.demandFactor}
          min={0.5}
          max={3}
          step={0.05}
          onChange={(raw) => update('demandFactor', raw)}
        />
        <NumberField
          label="Repair at"
          unit="min"
          value={params.repairAtMinute}
          min={1}
          max={Math.max(1, params.horizonMinutes - 1)}
          step={1}
          disabled={scenario !== 'maintenance_repair'}
          onChange={(raw) => update('repairAtMinute', raw)}
        />
      </div>

      <div className="flex flex-wrap gap-1.5">
        <PresetButton
          label="Nominal 60m"
          onClick={() =>
            onParamsChange({ ...params, horizonMinutes: 60, leakRate: 0, demandFactor: 1 })
          }
        />
        <PresetButton
          label="Leak 60m"
          onClick={() => {
            onScenarioChange('leak')
            onParamsChange({ ...params, horizonMinutes: 60, leakRate: 0.45, demandFactor: 1 })
          }}
        />
        <PresetButton
          label="Repair at 30m"
          onClick={() => {
            onScenarioChange('maintenance_repair')
            onParamsChange({
              ...params,
              horizonMinutes: 60,
              leakRate: 0.45,
              demandFactor: 1,
              repairAtMinute: 30,
            })
          }}
        />
      </div>

      {errors.length > 0 ? (
        <ul role="alert" className="space-y-0.5 rounded border border-warn/40 bg-warn/10 px-2 py-1.5 text-[10px] text-warn">
          {errors.map((message) => (
            <li key={message}>{message}</li>
          ))}
        </ul>
      ) : null}

      {mismatch ? (
        <p className="rounded border border-warn/40 bg-warn/10 px-2 py-1.5 text-[10px] text-warn">
          Displayed results are for <strong>{scenarioLabel(lastRunScenario)}</strong>. Run again to
          compare the selected scenario.
        </p>
      ) : null}

      {status === 'error' && error ? (
        <p role="alert" className="rounded border border-critical/40 bg-critical/10 px-2 py-1.5 text-[10px] leading-relaxed text-critical">
          {error}
        </p>
      ) : null}

      <div className="flex items-center gap-2">
        <button
          type="button"
          onClick={onRun}
          disabled={loading || errors.length > 0}
          className="rounded bg-accent px-3 py-1.5 text-xs font-medium text-white hover:bg-accent/90 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {loading ? 'Running…' : 'Run baseline + scenario'}
        </button>
        {loading ? (
          <button
            type="button"
            onClick={onCancel}
            className="rounded border border-border px-2.5 py-1.5 text-xs text-muted hover:border-critical/50 hover:text-critical"
          >
            Cancel
          </button>
        ) : null}
      </div>

      {status === 'success' && lastRunScenario ? (
        <p className="text-[10px] text-muted">
          Last run: <span className="text-ink">{scenarioLabel(lastRunScenario)}</span>
          {horizonSupported === false ? (
            <span className="ml-1 text-warn">· horizon beyond validated range</span>
          ) : null}
        </p>
      ) : null}

      <p className="text-[10px] leading-relaxed text-muted">
        Runs two authoritative backend rollouts with identical parameters. The browser never
        simulates and the result is not a recommendation.
      </p>
    </section>
  )
}

interface NumberFieldProps {
  label: string
  unit: string
  value: number
  min: number
  max: number
  step: number
  disabled?: boolean
  onChange: (raw: string) => void
}

function NumberField({
  label,
  unit,
  value,
  min,
  max,
  step,
  disabled = false,
  onChange,
}: NumberFieldProps) {
  return (
    <label className={`flex flex-col gap-0.5 text-[10px] ${disabled ? 'opacity-50' : ''}`}>
      <span className="text-muted">
        {label} <span className="normal-case">({unit})</span>
      </span>
      <input
        type="number"
        value={value}
        min={min}
        max={max}
        step={step}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
        className="w-full rounded border border-border bg-surface px-2 py-1 font-mono text-xs text-ink focus:border-accent focus:outline-none disabled:cursor-not-allowed"
      />
    </label>
  )
}

function PresetButton({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="rounded border border-border px-2 py-1 text-[10px] text-muted hover:border-accent/50 hover:text-ink"
    >
      {label}
    </button>
  )
}

function validateParams(
  params: TwinRunParams,
  scenario: TwinSimulationRequestScenario,
): string[] {
  const errors: string[] = []
  if (!Number.isFinite(params.horizonMinutes) || params.horizonMinutes < 10 || params.horizonMinutes > 240) {
    errors.push('Horizon must be between 10 and 240 simulated minutes.')
  }
  if (!Number.isFinite(params.leakRate) || params.leakRate < 0 || params.leakRate > 1.5) {
    errors.push('Leak rate must be between 0 and 1.5 bar/min.')
  }
  if (!Number.isFinite(params.demandFactor) || params.demandFactor < 0.5 || params.demandFactor > 3) {
    errors.push('Demand factor must be between 0.5 and 3.')
  }
  if (
    scenario === 'maintenance_repair' &&
    (!Number.isFinite(params.repairAtMinute) ||
      params.repairAtMinute < 1 ||
      params.repairAtMinute >= params.horizonMinutes)
  ) {
    errors.push('Repair minute must be at least 1 and before the horizon.')
  }
  return errors
}
